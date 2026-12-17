"""Watchdog independente do executor.
- verifica a cada CHECK_INTERVAL (60s); investiga após STALL_AFTER (300s) sem sinal;
- sinais de ATIVIDADE (saída, mudança no workspace) provam vida, não progresso;
- PROGRESSO real = hash do workspace mudou entre tentativas (ver engine.stagnation);
- leases com expiração + compare-and-set evitam execução duplicada;
- recover() devolve à fila tarefas órfãs após reinício."""
from __future__ import annotations
import json, os, threading, time
from contextlib import contextmanager

from . import sandbox, security, states
from .db import transaction      # reexportado: o motor usa watchdog.transaction

CHECK_INTERVAL = 60
STALL_AFTER = 300
LEASE_TTL = 120
MAX_RECOVERIES = 3      # na 3ª recuperação seguida sem tentativa concluída a tarefa é bloqueada


def acquire(db, task_id, owner, ttl=LEASE_TTL):
    now = time.time()
    return db.cas("UPDATE tasks SET state='running', lease_owner=?, lease_expires=?, last_activity=?, updated=? "
                  "WHERE id=? AND (state='ready' OR (state='running' AND lease_expires<?))",
                  (owner, now + ttl, now, now, task_id, now))


def renew(db, task_id, owner, ttl=LEASE_TTL):
    now = time.time()
    return db.cas("UPDATE tasks SET lease_expires=?, updated=? WHERE id=? AND lease_owner=? AND state='running'",
                  (now + ttl, now, task_id, owner))


def release(db, task_id, owner, state):
    return db.cas("UPDATE tasks SET state=?, lease_owner=NULL, lease_expires=0, updated=? WHERE id=? AND lease_owner=?",
                  (state, time.time(), task_id, owner))


STAGES = ("awaiting_audit", "awaiting_push")


def claim_stage(db, task_id, owner, ttl=LEASE_TTL):
    """Lease exclusiva das etapas de auditoria/publicação (o estado não muda). Sem ela dois motores leriam a mesma
    tarefa em 'awaiting_audit'/'awaiting_push' e ambos auditariam e publicariam. Compare-and-set: só assume se a
    lease estiver livre, vencida ou já for deste motor."""
    now = time.time()
    return db.cas("UPDATE tasks SET lease_owner=?, lease_expires=?, updated=? WHERE id=? AND state IN (?,?) "
                  "AND (lease_owner IS NULL OR lease_owner=? OR lease_expires<?)",
                  (owner, now + ttl, now, task_id, *STAGES, owner, now))


def handoff_stage(db, task_id, owner, state, ttl=LEASE_TTL):
    """'running' -> etapa (auditoria/publicação) SEM soltar a lease: nenhum outro motor assume no intervalo."""
    now = time.time()
    return db.cas("UPDATE tasks SET state=?, lease_expires=?, updated=? WHERE id=? AND lease_owner=? AND state='running'",
                  (state, now + ttl, now, task_id, owner))


def renew_stage(db, task_id, owner, ttl=LEASE_TTL):
    now = time.time()
    return db.cas("UPDATE tasks SET lease_expires=?, updated=? WHERE id=? AND lease_owner=? AND state<>'running'",
                  (now + ttl, now, task_id, owner))


def release_stage(db, task_id, owner):
    """Solta a lease de etapa (qualquer estado final, exceto 'running', que pertence a acquire/release)."""
    return db.cas("UPDATE tasks SET lease_owner=NULL, lease_expires=0, updated=? WHERE id=? AND lease_owner=? "
                  "AND state<>'running'", (time.time(), task_id, owner))


def checkpoint(db, task_id, **data):
    db.update("tasks", task_id, checkpoint=data, updated=time.time())
    db.event("checkpoint", task_id, **{k: v for k, v in data.items() if k != "output"})


def _block_issue(db, task_id, n):
    from . import issues
    return issues.open_issue(db, "ERRO", f"Tarefa {task_id} recuperada {n} vezes seguidas sem concluir tentativa; bloqueada",
                             "alta", task_id, fingerprint=f"recov-{task_id}")


def _recover_one(db, task_id, now, contar=True):
    """Recupera UMA tarefa em transação única: rechecagem da lease vencida, contador, transição e ocorrência são
    gravados juntos ou não são gravados. Quem perde a corrida (outra chamada já recuperou) não conta nada.
    Retorna (recuperada?, valor de pid:<id> a tratar após o commit)."""
    lock = " FOR UPDATE" if db.pg else ""
    with transaction(db):
        if not db.one(f"SELECT id FROM tasks WHERE id=? AND state='running' AND lease_expires<?{lock}", (task_id, now)):
            return False, None                       # já recuperada/renovada por outro: nada a contar
        pid_val = db.get_ctl(f"pid:{task_id}")
        if pid_val and pid_val != "0":
            db.set_ctl(f"pid:{task_id}", "0")
        n = int(db.get_ctl(f"recov:{task_id}") or 0) + contar    # recuperações seguidas sem tentativa concluída
        db.set_ctl(f"recov:{task_id}", str(n))
        new_state = "blocked" if contar and n >= MAX_RECOVERIES else "ready"
        if not db.cas("UPDATE tasks SET state=?, lease_owner=NULL, lease_expires=0 WHERE id=? AND state='running' "
                      "AND lease_expires<?", (new_state, task_id, now)):
            raise RuntimeError(f"transição de recuperação da tarefa {task_id} não aplicada")   # ROLLBACK de tudo
        if new_state == "blocked":
            _block_issue(db, task_id, n)
            db.event("recovery_limit", task_id, recoveries=n)
        else:
            db.event("recovered", task_id, reason="lease expirada" if contar else "o computador desligou")
    return True, pid_val


def _kill_orphan(db, task_id, val):
    pid_s, _, ct = val.partition(":")
    cur = sandbox.proc_ctime(int(pid_s))
    if cur is None:
        return                                      # já morreu (ex.: Job Object)
    if ct and int(ct) == cur:                       # mesma identidade (pid + horário de criação): é o nosso executor
        from .adapters import kill_pid_tree
        kill_pid_tree(int(pid_s))
        db.event("orphan_killed", task_id, pid=int(pid_s))
    else:                                           # PID reutilizado por outro processo: NÃO matar
        db.event("orphan_pid_reused", task_id, pid=int(pid_s))


def _repair_blocked_without_issue(db):
    """Estado legado (gravado antes da transação única): tarefa bloqueada pelo limite sem ocorrência aberta depois do
    último incremento do contador. Abre a ocorrência que faltou."""
    for t in db.rows("SELECT id FROM tasks WHERE state='blocked'"):
        c = db.one("SELECT value, ts FROM control WHERE key=?", (f"recov:{t['id']}",))
        if not c or int(c["value"] or 0) < MAX_RECOVERIES:
            continue
        if db.one("SELECT id FROM issues WHERE fingerprint=? AND created>=?", (f"recov-{t['id']}", c["ts"])):
            continue
        with transaction(db):
            _block_issue(db, t["id"], int(c["value"]))
            db.event("recovery_limit_repaired", t["id"], recoveries=int(c["value"]))


def recover(db, desligou=None):
    """Após reinício: tarefas 'running' com lease expirada voltam a 'ready' (checkpoint preservado); na
    MAX_RECOVERIES-ª recuperação seguida sem tentativa concluída ficam 'blocked' com ocorrência vinculada.
    `desligou` = quando o computador ligou de novo: quem rodava antes disso parou por causa do desligamento, volta na hora (sem
    esperar a lease vencer) e não conta como recuperação perdida."""
    now = time.time()
    done = []
    for o in db.rows("SELECT id FROM tasks WHERE state='running' AND updated<?", (desligou,)) if desligou else ():
        if _recover_one(db, o["id"], 9e15, contar=False)[0]:     # o processo morreu com o computador: não há órfão a encerrar
            done.append(o["id"])
    if desligou:        # etapa de auditoria/envio interrompida: solta a lease do motor que morreu
        db.exec("UPDATE tasks SET lease_owner=NULL, lease_expires=0 WHERE state IN (?,?) AND updated<?", (*STAGES, desligou))
    orphans = db.rows("SELECT id FROM tasks WHERE state='running' AND lease_expires<?", (now,))
    for o in orphans:
        ok, pid_val = _recover_one(db, o["id"], now)
        if not ok:
            continue
        done.append(o["id"])
        if pid_val and pid_val != "0":
            _kill_orphan(db, o["id"], pid_val)       # efeito externo fora da transação; executor antigo é órfão
    _repair_blocked_without_issue(db)
    return done


class Monitor:
    """Instância por execução. Classifica a operação em 5 estados (ver states.py):
    em_andamento | paralisacao | permissao | autenticacao | sem_progresso.
    Regra de ouro: NUNCA interromper operação que avança. Sinais de PROGRESSO real = mudança de arquivos no
    workspace ou novo commit. Saída de texto prova vida, não progresso. Pedido de permissão/login só é
    confirmado se, após a linha suspeita, não houve saída nova nem progresso real durante `grace` segundos."""
    def __init__(self, db, task_id, owner, workdir, quiet_allowance=0, stall_after=STALL_AFTER,
                 check_interval=CHECK_INTERVAL, clock=time.time, lease_ttl=LEASE_TTL, heartbeat=None,
                 patterns=None, grace=20, no_progress_after=1800, no_progress_kill=None):
        self.db, self.task_id, self.owner, self.workdir = db, task_id, owner, workdir
        self.quiet_allowance = quiet_allowance   # janela declarada de operação silenciosa legítima
        self.stall_after, self.check_interval, self.clock = stall_after, check_interval, clock
        self.lease_ttl, self.heartbeat = lease_ttl, heartbeat
        self.patterns = states.compile_patterns(patterns)
        self.grace, self.no_progress_after, self.no_progress_kill = grace, no_progress_after, no_progress_kill
        self.last_signal = self.last_progress = clock(); self.last_hash = None; self.last_head = None
        self.stop_reason = ""; self.reason_line = ""; self.investigations = 0
        self.state = "em_andamento"; self.pending = None   # pending = (estado, hora, hash, hora_da_última_saída)
        self.tail = ""
        self._stop = threading.Event(); self._th = None

    def on_activity(self, kind="output", text=""):
        now = self.clock()
        self.last_signal = now
        if not text:
            return
        self.tail = (self.tail + text)[-4000:]
        st = states.classify_text(text, self.patterns)
        if st:
            self.pending = (st, now, self.last_hash, text.strip()[:200])
        elif self.pending:
            self.pending = None        # saída nova depois do "pedido": a operação seguiu em frente

    def should_stop(self):
        if self.db.get_ctl("paused") == "1" or self.db.get_ctl("emergency") == "1":
            return "cancel"
        return self.stop_reason

    def _head(self):
        try:
            with open(os.path.join(self.workdir, ".git", "HEAD")) as fh:
                ref = fh.read().strip()
            if ref.startswith("ref:"):
                with open(os.path.join(self.workdir, ".git", ref[5:].strip())) as fh:
                    return fh.read().strip()
            return ref
        except OSError:
            return None

    def check_once(self):
        """Uma verificação. Retorna 'ok' | 'investigando' | 'stalled' | 'permissao' | 'autenticacao' | 'sem_progresso'."""
        renew(self.db, self.task_id, self.owner, self.lease_ttl)
        if self.heartbeat:
            heartbeat_file(self.heartbeat)        # motor vivo mesmo com executor longo: o supervisor externo não o mata
        now = self.clock()
        try:
            h = security.tree_hash(self.workdir)
        except OSError:
            h = self.last_hash
        head = self._head()
        progressed = (self.last_hash is not None and h != self.last_hash) or (self.last_head is not None and head != self.last_head)
        self.last_hash, self.last_head = h, head
        if progressed:
            self.last_signal = self.last_progress = now     # progresso real: arquivos ou commits
            self.pending = None
            self.state = "em_andamento"
            return "ok"
        if self.pending:
            if self.pending[2] is None:
                self.pending = (self.pending[0], self.pending[1], h, self.pending[3])
            st, t0, h0, line = self.pending
            if now - t0 >= self.grace and h == h0:
                self.stop_reason, self.reason_line = st, line
                self.state = st
                self.db.event(f"watchdog_{st}", self.task_id, line=line)
                return st
        idle = now - self.last_signal
        limit = self.stall_after + self.quiet_allowance
        if idle >= limit:
            self.stop_reason = "stall"; self.state = "paralisacao"
            self.db.event("watchdog_stall", self.task_id, idle=round(idle))
            return "stalled"
        if idle >= self.stall_after:
            self.investigations += 1; self.state = "em_andamento"
            self.db.event("watchdog_investigate", self.task_id, idle=round(idle))
            return "investigando"       # operação demorada declarada: tolerada até o limite
        if now - self.last_progress >= self.no_progress_after:
            if self.state != "sem_progresso":
                self.db.event("watchdog_no_progress", self.task_id, since=round(now - self.last_progress))
            self.state = "sem_progresso"
            if self.no_progress_kill and now - self.last_progress >= self.no_progress_kill:
                self.stop_reason = "no_progress"
            return "sem_progresso"      # vivo (há saída) mas sem avanço real: sinalizado; só encerra se configurado
        self.state = "em_andamento"
        return "ok"

    def start(self):
        def loop():
            while not self._stop.wait(self.check_interval):
                self.check_once()
        self._th = threading.Thread(target=loop, daemon=True); self._th.start()

    def stop(self):
        self._stop.set()


@contextmanager
def keepalive(beat, interval):
    """Sinal de vida durante etapas longas do PRÓPRIO motor (testes, auditoria), que têm timeout próprio. Sem isto a
    guarda toma a etapa por travamento, mata o daemon e a tarefa recomeça em laço, sem gastar tentativa."""
    stop = threading.Event()

    def loop():
        while True:
            try:
                beat()
            except Exception:
                pass                        # falha pontual de banco/arquivo: tenta no próximo ciclo
            if stop.wait(interval):
                return
    th = threading.Thread(target=loop, daemon=True); th.start()
    try:
        yield
    finally:
        stop.set(); th.join(timeout=5)


def heartbeat_file(path):
    """Usado pelo supervisor externo: o motor toca este arquivo a cada ciclo."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(str(time.time()))
