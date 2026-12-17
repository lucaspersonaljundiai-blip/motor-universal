"""Guarda externa (watchdog do motor), independente do aplicativo Claude.
Processo de longa duração, lançado pelo Agendador de Tarefas do Windows (logon + relançamento por repetição de 1 min).
A cada `interval` (60 s): confere o daemon do motor (processo vivo + heartbeat recente) e o recupera se preciso.
- instância única (lock com pid vivo) além de MultipleInstancesPolicy=IgnoreNew do agendador;
- o daemon roda dentro de um Job Object (se a guarda morrer, o daemon morre; a próxima guarda inicia um só);
- respeita pausa manual e emergência: NÃO inicia o motor enquanto paused/emergency=1 (nunca escreve paused=0);
- checkpoints ficam no banco do motor (a guarda não os toca); registra falhas e recuperações em state/guard.log (sem segredos)."""
from __future__ import annotations
import argparse, os, subprocess, sys, time

from . import publica, release, sandbox
from .adapters import kill_pid_tree
from .db import Db

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


UNKNOWN = "?"          # o processo existe, mas a identidade não pôde ser lida


def _filetime_to_epoch(ft):
    return ft / 10_000_000 - 11_644_473_600


def process_mark(pid):
    """Identidade do processo além do pid (o Windows reaproveita pids): horário de criação, como texto.
    None = não existe (ou já terminou); UNKNOWN = existe, mas não dá para ler."""
    if not pid or pid < 0:
        return None
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return None
        except OSError:
            return UNKNOWN
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                return fh.read().rsplit(")", 1)[1].split()[19]        # starttime
        except (OSError, IndexError):
            return UNKNOWN
    import ctypes
    from ctypes import wintypes as wt
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes, k.OpenProcess.restype = [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE
    k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
    k.CloseHandle.argtypes = [wt.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)                              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None if ctypes.get_last_error() == 87 else UNKNOWN      # 87 = pid inexistente
    try:
        code, t = wt.DWORD(), [wt.FILETIME() for _ in range(4)]
        if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:   # 259 = ainda em execução
            return None
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return UNKNOWN
        return str((t[0].dwHighDateTime << 32) | t[0].dwLowDateTime)
    finally:
        k.CloseHandle(h)


def pid_alive(pid):
    return process_mark(pid) is not None


SEM_MOTOR = {"banco_inacessivel": ("não consigo ler o banco do motor", "nada a fazer, tento de novo a cada minuto"),
             "release_invalida": ("nenhuma versão íntegra do motor para ligar", "publicar uma versão")}


def boot_time():
    """Quando o sistema ligou (epoch), ou None se não for possível saber."""
    if os.name != "nt":
        return None
    import ctypes
    k = ctypes.WinDLL("kernel32"); k.GetTickCount64.restype = ctypes.c_ulonglong
    return time.time() - k.GetTickCount64() / 1000


class AlreadyRunning(Exception):
    pass


class Guard:
    def __init__(self, command, workdir, state_dir=None, db_path=None, heartbeat=None, hb_timeout=180, interval=60,
                 clock=time.time):
        self.command, self.workdir = list(command), workdir
        self.state = state_dir or os.path.join(ROOT, "state")
        os.makedirs(self.state, exist_ok=True)
        self.db_path = db_path or os.path.join(self.state, "motor.db")
        self.heartbeat = heartbeat or os.path.join(self.state, "heartbeat")
        self.lock_path = os.path.join(self.state, "guard.lock")
        self.log_path = os.path.join(self.state, "guard.log")
        self.hb_timeout, self.interval, self.clock = hb_timeout, interval, clock
        self.proc = None; self.job = None; self.started_at = 0.0; self.restarts = 0; self.release_id = None; self.update_at = None
        self.publicacao = None                               # publicação automática conferida por este guarda
        self.swap_wait = None                                # versão nova aguardando o motor sair de uma tarefa (ocorrência 90)

    # ---- log / lock
    def log(self, event, **kv):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {event} " + " ".join(f"{k}={v}" for k, v in kv.items())
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def _read_lock(self):
        """(pid, identidade) gravados no lock; identidade None no formato antigo (só o pid)."""
        try:
            with open(self.lock_path, encoding="utf-8") as fh:
                parts = fh.read().split()
            return (int(parts[0]) if parts else 0), (parts[1] if len(parts) > 1 else None)
        except (OSError, ValueError):
            return 0, None

    def _holder_alive(self, pid, mark):
        """O dono do lock ainda é o MESMO processo? Pid reaproveitado por outro programa não conta. Na dúvida, sim."""
        now = process_mark(pid)
        if now is None:
            return False
        try:
            written = os.path.getmtime(self.lock_path)
        except OSError:
            written = None
        if now == UNKNOWN or mark == UNKNOWN:
            boot = boot_time()                               # lock anterior ao último boot: o dono não existe mais
            return not (boot and written and written < boot - 5)
        if mark is not None:
            return now == mark
        if os.name != "nt" or written is None:
            return True
        return _filetime_to_epoch(int(now)) <= written + 5   # formato antigo: quem nasceu depois do lock não é o dono

    def _log_duplicate(self, pid):
        """Registra a desistência uma vez: o agendador tenta de novo a cada minuto."""
        try:
            with open(self.log_path, encoding="utf-8", errors="replace") as fh:
                last = fh.read().splitlines()[-1]
        except (OSError, IndexError):
            last = ""
        if not last.endswith(f"guarda_duplicada pid={pid}"):
            self.log("guarda_duplicada", pid=pid)

    def acquire(self):
        """Lock de instância única (pid + horário de criação); lock de processo morto é retomado (log 'lock_obsoleto')."""
        content = f"{os.getpid()} {process_mark(os.getpid()) or UNKNOWN}".encode()
        for _ in range(2):
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, content); os.close(fd)
                return
            except FileExistsError:
                other, mark = self._read_lock()
                if other and other != os.getpid() and self._holder_alive(other, mark):
                    self._log_duplicate(other)
                    raise AlreadyRunning(f"guarda já em execução (pid {other})")
                self.log("lock_obsoleto", pid=other)
                try:
                    os.remove(self.lock_path)
                except OSError:
                    pass
        raise AlreadyRunning("não foi possível obter o lock")

    def release(self):
        try:
            if self._read_lock()[0] == os.getpid():
                os.remove(self.lock_path)
        except OSError:
            pass

    # ---- controle humano (somente leitura)
    def human_halt(self):
        dsn = os.environ.get("MOTOR_DSN")        # PostgreSQL: não há arquivo local; o controle está no servidor
        if not dsn and not os.path.exists(self.db_path):
            return None
        db = None
        try:
            db = Db(self.db_path)
            if db.get_ctl("emergency") == "1":
                return "emergencia"
            if db.get_ctl("paused") == "1":
                return "pausado"
        except Exception as e:
            # sem ler o controle humano não se inicia nada (falha fechada); só o tipo do erro vai ao log (DSN é segredo)
            self.log("controle_ilegivel", erro=type(e).__name__)
            return "banco_inacessivel"
        finally:
            if db is not None:
                db.close()
        return None

    # ---- troca de versão só entre tarefas (ocorrência 90)
    def _banco_ausente(self):
        return not os.environ.get("MOTOR_DSN") and not os.path.exists(self.db_path)

    def troca_segura(self, new_short):
        """True só se o motor NÃO está no meio de uma tarefa. Handshake: grava o pedido ('troca_pendente') e DEPOIS lê
        'motor_ocupado'; o motor faz o inverso (marca ocupado e depois lê o pedido). Sem banco não há tarefa em andamento.
        Erro de leitura = False (falha fechada: adia a troca)."""
        if self._banco_ausente():
            return True
        db = None
        try:
            db = Db(self.db_path)
            db.set_ctl("troca_pendente", new_short)
            return db.get_ctl("motor_ocupado") != "1"
        except Exception as e:
            self.log("controle_ilegivel", erro=type(e).__name__)   # só o tipo do erro vai ao log (DSN é segredo)
            return False
        finally:
            if db is not None:
                db.close()

    def _limpar_pedido_troca(self):
        """Retira o pedido de troca ('0'). Sem isso um pedido antigo faria o motor recusar tarefas para sempre."""
        if self._banco_ausente():
            return
        db = None
        try:
            db = Db(self.db_path)
            db.set_ctl("troca_pendente", "0")
        except Exception as e:
            self.log("controle_ilegivel", erro=type(e).__name__)
        finally:
            if db is not None:
                db.close()

    # ---- daemon
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def hb_age(self):
        try:
            return self.clock() - os.path.getmtime(self.heartbeat)
        except OSError:
            return self.clock() - self.started_at

    def stop_daemon(self, why):
        if self.proc is not None:
            if self.job is not None:
                self.job.terminate(); self.job.close(); self.job = None
            kill_pid_tree(self.proc.pid)
            self.log("daemon_encerrado", why=why, pid=self.proc.pid)
            self.proc = None

    def build_env(self, pinned=None):
        """Com release congelada: o daemon roda do código COMMITADO (PYTHONPATH), com estado compartilhado do repositório.
        `pinned` = (short, path) JÁ VALIDADO por resolve_release(); nunca se relê CURRENT entre validar e executar."""
        env = os.environ.copy()
        short, path = pinned if pinned is not None else release.current(self.state)
        self.release_id = short
        if path:
            env["PYTHONPATH"] = path + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            env["MOTOR_DB"], env["MOTOR_HEARTBEAT"] = self.db_path, self.heartbeat
            env.setdefault("MOTOR_ADAPTERS", os.path.join(ROOT, "config", "adapters.json"))
        return env

    def _problems(self, short):
        """Violações da release `short` (íntegra e não marcada ruim = []). Nunca levanta exceção (falha fechada)."""
        try:
            bad = release.verify(self.state, short)
            if not bad and release.is_bad(self.state, short):
                bad = ["marcada_ruim"]
            return bad
        except Exception as e:
            return ["verificacao_falhou:" + type(e).__name__]

    def release_state(self):
        """Estado de controle SEM efeitos colaterais: ('arvore', None) se nunca houve release; ('ok', short) release íntegra;
        ('invalida', short|None) CURRENT perdido/corrompido/sem pasta, release adulterada ou BAD ilegível/marcado."""
        if not os.path.lexists(release.current_path(self.state)):
            return ("invalida" if release.had_release(self.state) else "arvore"), None
        short = release.current(self.state)[0]
        if short is None:
            return "invalida", None
        return ("invalida" if self._problems(short) else "ok"), short

    def resolve_release(self):
        """Valida a release atual ANTES de executar e devolve exatamente o que foi validado:
        ('arvore', None) | ('release', (short, path)) | None (nada seguro para rodar). Inválida -> rollback p/ PREVIOUS íntegra."""
        for _ in range(3):
            if not os.path.lexists(release.current_path(self.state)) and not release.had_release(self.state):
                return "arvore", None                        # nunca houve release: modo árvore (desenvolvimento)
            short, path = release.current(self.state)
            bad = ["current_invalido"] if short is None else self._problems(short)
            if not bad:
                return "release", (short, path)
            self.log("release_reprovada", release=short or "-", motivos=";".join(bad)[:200])
            rb = release.rollback(self.state)
            if not rb[0]:
                break
            self.log("rollback", de=short or "-", para=rb[0])   # a release revertida é revalidada na próxima volta
        self.log("rollback_indisponivel", release="-"); return None

    def conferir_publicacao(self):
        """Publicação automática: confere a versão nova ANTES de ligar o motor nela; se falhar, volta para a anterior sozinho.
        Devolve o motivo da volta ('' = nada a desfazer)."""
        self.publicacao = None
        short, path = release.current(self.state)
        dados = publica.pendente(self.state, short) if short else None
        if not dados or self._problems(short):
            return ""                                        # release adulterada já é tratada em resolve_release
        motivo = publica.conferir(self.state, path, dados, self.db_path, self.workdir)
        self.publicacao = None if motivo else dados
        self.log("publicacao_conferida", release=short, ok=not motivo)
        if motivo:
            rb = release.rollback(self.state)
            self.update_at = None
            self.log("rollback" if rb[0] else "rollback_indisponivel", de=short, para=rb[0] or "-")
        self._registrar_publicacao(dados, motivo)
        return motivo

    def _registrar_publicacao(self, dados, motivo):
        db = None
        try:
            db = None if self._banco_ausente() else Db(self.db_path)
            publica.registrar(self.state, dados, motivo, db)
        except Exception as e:                               # registrar nunca impede o motor de voltar a rodar
            self.log("registro_falhou", erro=type(e).__name__)
        finally:
            if db is not None:
                db.close()

    def ensure_release_ok(self):
        return self.resolve_release() is not None

    def start_daemon(self, reason):
        self.proc = None
        res = self.resolve_release()
        if res is None:
            return                                           # falha fechada: nunca cai na árvore de trabalho
        mode, pinned = res
        if mode == "arvore":
            env = self.build_env((None, None))
        else:
            env = self.build_env(pinned)
        self.job = sandbox.JobObject(max_processes=512, max_memory_mb=16384)
        self._limpar_pedido_troca()                        # daemon novo (o anterior já morreu): nenhum pedido antigo o bloqueia
        self.swap_wait = None
        cwd = self.workdir if os.path.isdir(self.workdir) else ROOT
        if mode == "release":
            # 'python -m' poe o cwd ANTES do PYTHONPATH no sys.path: com cwd na arvore de trabalho o daemon importava o
            # codigo nao congelado (e a integridade disparava a cada edicao). Roda do cwd da release validada.
            cwd = pinned[1]
        self.proc = subprocess.Popen(self.command, cwd=cwd, env=env,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=NO_WINDOW)
        if self.job is not None:
            self.job.assign(self.proc)
        self.started_at = self.clock()
        self.update_at = self.started_at if reason == "atualizacao" else self.update_at
        self.log("daemon_iniciado", reason=reason, pid=self.proc.pid, release=self.release_id or "arvore")

    def run_once(self):
        """Uma verificação. Retorna: 'ok' | 'iniciado' | 'recuperado' | 'pausado' | 'emergencia' | 'banco_inacessivel'."""
        if self.running():
            # a cada verificação: CURRENT/BAD/integridade são reconferidos com o daemon rodando (corrupção em execução)
            status, now_rel = self.release_state()
            if status == "invalida":
                self.log("release_reprovada_em_execucao", release=now_rel or "-", rodando=self.release_id or "arvore")
                self.stop_daemon("release_invalida")          # nunca segue rodando com controle corrompido/adulterado
                if (h := self.human_halt()):
                    return h
                self.start_daemon("release_invalida"); return "recuperado" if self.proc else "release_invalida"
            if status == "ok" and now_rel != self.release_id:  # nova versão publicada: troca explícita e rastreável
                if not self.troca_segura(now_rel):            # ocorrência 90: NUNCA matar uma tentativa em andamento
                    if self.swap_wait != now_rel:
                        self.log("troca_adiada", de=self.release_id or "arvore", para=now_rel, motivo="tentativa_em_andamento")
                        self.swap_wait = now_rel
                    return "troca_adiada"                     # tenta de novo na próxima verificação, entre tarefas
                self.log("nova_versao", de=self.release_id or "arvore", para=now_rel)
                self.stop_daemon("atualizacao")
                if (h := self.human_halt()):
                    return h
                # depois de uma volta, a anterior não é "atualização": uma queda dela não pode marcá-la como ruim
                self.start_daemon("volta_automatica" if self.conferir_publicacao() else "atualizacao"); return "atualizado" if self.proc else "release_invalida"
            self.swap_wait = None
            self._limpar_pedido_troca()                       # sem troca a fazer: nenhum pedido antigo fica pendurado
            if status == "arvore" and self.release_id and self._problems(self.release_id):
                self.stop_daemon("release_invalida")          # sem CURRENT, mas a release em execução foi adulterada
                if (h := self.human_halt()):
                    return h
                self.start_daemon("release_invalida"); return "recuperado" if self.proc else "release_invalida"
            if self.hb_age() > self.hb_timeout:
                self.log("falha_detectada", tipo="heartbeat_obsoleto", idade=round(self.hb_age()))
                self.stop_daemon("heartbeat")
                if (h := self.human_halt()):
                    return h
                self.restarts += 1; self.start_daemon("recuperacao_heartbeat")
                return "recuperado" if self.proc else "release_invalida"
            return "ok"
        crashed = self.proc is not None
        if crashed:
            self.log("falha_detectada", tipo="daemon_morreu", rc=self.proc.returncode)
            if self.update_at and self.clock() - self.update_at < 120 and self.release_id:
                self.log("atualizacao_falhou", release=self.release_id)      # morreu logo após atualizar: reverte
                rb = release.rollback(self.state)
                self.log("rollback" if rb[0] else "rollback_indisponivel", de=self.release_id, para=rb[0] or "-")
                self._registrar_publicacao(self.publicacao or {"sha": self.release_id, "de": rb[0]}, "o motor caiu logo depois de ligar nela")
            self.update_at = None; self.proc = None
        h = self.human_halt()
        if h:
            self.log("nao_inicia", motivo=h)                 # a pausa/emergência de Lucas prevalece
            return h
        if crashed:
            self.restarts += 1; self.start_daemon("recuperacao_queda")
            return "recuperado" if self.proc else "release_invalida"
        self.start_daemon("inicio"); return "iniciado" if self.proc else "release_invalida"

    def avisar(self, r):
        """O motor não pôde nem ligar (ele mesmo não consegue avisar): diz no diário uma vez por motivo."""
        if r in SEM_MOTOR and r != getattr(self, "_avisado", None):
            publica.anotar(self.state, "Parado por: {}. Para voltar: {}.".format(*SEM_MOTOR[r]), "falta")
        self._avisado = r

    def loop(self):
        self.acquire(); self.log("guarda_iniciada", pid=os.getpid())
        try:
            while True:
                try:
                    self.avisar(self.run_once())
                except Exception as e:                       # a guarda nunca morre por erro de uma verificação
                    self.log("erro_na_verificacao", erro=type(e).__name__)
                time.sleep(self.interval)
        finally:
            self.stop_daemon("guarda_encerrando"); self.release()


def default_command(workdir):
    return [sys.executable, "-P", "-m", "motor.cli", "daemon", "--workdir", workdir]


def main(argv=None):
    ap = argparse.ArgumentParser("motor.guard")
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--interval", type=float, default=60)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args(argv)
    g = Guard(default_command(a.workdir), a.workdir, interval=a.interval)
    try:
        if a.once:
            g.acquire(); print(g.run_once()); return 0
        g.loop()
    except AlreadyRunning as e:
        print(str(e), file=sys.stderr); return 0              # duplicada: sai sem erro (agendador relança por repetição)
    return 0


if __name__ == "__main__":
    sys.exit(main())


TASK_NAME = "MotorUniversalGuard"


def render_task_xml(user, py, root, workdir):
    """Definição da tarefa do Agendador (sem instalar): logon + relançamento a cada 1 min, instância única,
    sem privilégio administrativo (LeastPrivilege/InteractiveToken, sem senha), sem limite de tempo, reinício em falha."""
    from xml.sax.saxutils import escape as x
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Motor Universal - guarda externa. Reinicia o motor se cair ou travar. Respeita pausa manual e emergência.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{x(user)}</UserId>
    </LogonTrigger>
    <TimeTrigger>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
      <Repetition>
        <Interval>PT1M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{x(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <AllowHardTerminate>true</AllowHardTerminate>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Hidden>true</Hidden>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{x(py)}</Command>
      <Arguments>-m motor.guard --workdir "{x(workdir)}"</Arguments>
      <WorkingDirectory>{x(root)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def write_task_xml(workdir, out=None):
    user = f"{os.environ.get('USERDOMAIN', '')}{chr(92)}{os.environ.get('USERNAME', '')}"
    out = out or os.path.join(ROOT, "state", TASK_NAME + ".xml")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-16") as fh:
        fh.write(render_task_xml(user, sys.executable, ROOT, workdir))
    install = f'schtasks /Create /TN "{TASK_NAME}" /XML "{out}"'
    return out, {"instalar": install, "iniciar_agora": f'schtasks /Run /TN "{TASK_NAME}"',
                 "consultar": f'schtasks /Query /TN "{TASK_NAME}" /V /FO LIST', "remover": f'schtasks /Delete /TN "{TASK_NAME}" /F'}
