"""Isolamento e restrição de acesso dos executores.

1) Windows Job Object: o executor e TODOS os descendentes entram num job com
   KILL_ON_JOB_CLOSE (morrem se o motor morrer), limite de processos e de memória.
2) Execução numa CÓPIA do projeto (sem .git, state, segredos): o executor nunca toca o projeto real.
   Só volta ao projeto o que passa por sync_back: dentro do escopo, não protegido, não imutável, sem segredo.
3) IMMUTABLE_GLOBS: arquivos de permissões/política/configuração que nenhum executor pode alterar,
   independentemente da especificação da tarefa (a tarefa só pode ACRESCENTAR proteções).

LIMITES CONHECIDOS (ver ROADMAP): não há isolamento de sistema de arquivos em nível de SO (AppContainer/contêiner);
um executor malicioso ainda poderia ler arquivos legíveis pelo usuário fora da cópia. Mitiga-se com ambiente limpo,
restrição de ferramentas por CLI, sandbox próprio do Codex e verificação posterior de arquivos de configuração."""
from __future__ import annotations
import ctypes, errno, fnmatch, os, shutil, tempfile, time, uuid

from . import security, temporarios

IMMUTABLE_GLOBS = [
    ".claude/*", ".codex/*", ".git/*", ".github/*", ".mcp.json", ".vscode/*",
    "CLAUDE.md", "AGENTS.md", "SECURITY.md", "MISSION.md", "ACCEPTANCE.md",
    "config/*", "docs/permissions*", "docs/PERMISSION_POLICY.md", "state/*",
    ".env", ".env.*", "*credentials*", "*.pem", "*id_rsa*", "*.pth", "sitecustomize.py", "usercustomize.py",
]
COPY_SKIP = {".git", "state", "node_modules", ".venv", "__pycache__", ".claude", ".codex", ".vscode"}
IS_NT = os.name == "nt"


# ---------------------------------------------------------------- Job Object (Windows)
if IS_NT:
    from ctypes import wintypes as wt

    class _IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class _BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]

    class _EXT(ctypes.Structure):
        _fields_ = [("Basic", _BASIC), ("Io", _IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wt.HANDLE
    _k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    _k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    _k32.TerminateJobObject.argtypes = [wt.HANDLE, ctypes.c_uint]
    _k32.CloseHandle.argtypes = [wt.HANDLE]
    _k32.OpenProcess.restype = wt.HANDLE
    _k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = [wt.HANDLE]
    _ntdll.NtResumeProcess.restype = ctypes.c_long

LIMIT_ACTIVE_PROCESS, LIMIT_JOB_MEMORY, LIMIT_KILL_ON_CLOSE = 0x8, 0x200, 0x2000
CREATE_SUSPENDED = 0x4


def resume(popen):
    """Retoma um processo criado com CREATE_SUSPENDED (só depois de preso ao job). False se não conseguir."""
    if not IS_NT:
        return True
    try:
        return _ntdll.NtResumeProcess(int(popen._handle)) >= 0
    except (OSError, AttributeError, TypeError, ValueError):
        return False


def ligou_em():
    """Quando este computador ligou e o usuário entrou (epoch), ou None. A hora da entrada cobre a inicialização rápida do
    Windows, em que o relógio do sistema não zera ao desligar."""
    if not IS_NT:
        return None
    from ctypes import wintypes as wt

    class Info(ctypes.Structure):
        _fields_ = [("state", ctypes.c_int), ("sessao", wt.DWORD), ("n", wt.DWORD * 6), ("a", wt.WCHAR * 32), ("b", wt.WCHAR * 17),
                    ("c", wt.WCHAR * 21), ("conectou", ctypes.c_longlong), ("desconectou", ctypes.c_longlong),
                    ("tecla", ctypes.c_longlong), ("entrou", ctypes.c_longlong), ("agora", ctypes.c_longlong)]
    k = ctypes.WinDLL("kernel32"); k.GetTickCount64.restype = ctypes.c_ulonglong
    ligou = time.time() - k.GetTickCount64() / 1000
    try:
        w = ctypes.WinDLL("wtsapi32")
        w.WTSQuerySessionInformationW.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.DWORD)]
        w.WTSFreeMemory.argtypes = [ctypes.c_void_p]
        p, n = ctypes.c_void_p(), wt.DWORD()
        if w.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 24, ctypes.byref(p), ctypes.byref(n)):
            try:
                if n.value >= ctypes.sizeof(Info):
                    entrou = ctypes.cast(p, ctypes.POINTER(Info)).contents.entrou / 1e7 - 11_644_473_600
                    if ligou < entrou <= time.time():
                        ligou = entrou
            finally:
                w.WTSFreeMemory(p)
    except OSError:
        pass
    return ligou


def proc_ctime(pid):
    """Horário de criação do processo (identidade estável: PIDs são reutilizados). None se não existe."""
    if not IS_NT:
        try:
            return int(os.stat(f"/proc/{int(pid)}").st_ctime_ns)
        except OSError:
            return None
    h = _k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        c, e, k, u = (wt.FILETIME() for _ in range(4))
        if not _k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        return (c.dwHighDateTime << 32) | c.dwLowDateTime
    finally:
        _k32.CloseHandle(h)


class JobObject:
    """No-op fora do Windows (a morte da árvore segue por kill_tree)."""
    def __init__(self, max_processes=64, max_memory_mb=6144):
        self.h = None
        if not IS_NT:
            return
        h = _k32.CreateJobObjectW(None, None)
        if not h:
            return
        info = _EXT()
        info.Basic.LimitFlags = LIMIT_KILL_ON_CLOSE | LIMIT_ACTIVE_PROCESS | LIMIT_JOB_MEMORY
        info.Basic.ActiveProcessLimit = int(max_processes)
        info.JobMemoryLimit = int(max_memory_mb) * 1024 * 1024
        if _k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            self.h = h
        else:
            _k32.CloseHandle(h)

    @property
    def active(self):
        return self.h is not None

    def assign(self, popen):
        if self.h is None:
            return False
        return bool(_k32.AssignProcessToJobObject(self.h, int(popen._handle)))

    def terminate(self):
        if self.h is not None:
            _k32.TerminateJobObject(self.h, 1)

    def close(self):
        """Fechar o handle com KILL_ON_JOB_CLOSE encerra qualquer descendente remanescente."""
        if self.h is not None:
            _k32.CloseHandle(self.h); self.h = None


# ---------------------------------------------------------------- cópia isolada + sincronização controlada
def _match(rel, globs):
    return any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(rel.lower(), g.lower()) for g in globs)


def _aside(path):
    """Tira `path` do lugar com UMA renomeação atômica para um nome único na mesma pasta e devolve esse nome
    (None se não havia nada). O conteúdo afastado é exatamente o que estava no projeto naquele instante:
    verificar ESSE conteúdo elimina a janela entre "verificar" e "sobrescrever/remover"."""
    if not os.path.lexists(path):
        return None
    d = os.path.dirname(path)
    while True:
        bak = os.path.join(d, f".motor-bak-{uuid.uuid4().hex}")
        if not os.path.lexists(bak):
            break
    try:
        os.rename(path, bak)
    except FileNotFoundError:
        return None
    return bak


def _place(src, dst):
    """Move `src` para `dst` SEM sobrescrever: FileExistsError se `dst` já existir (alguém gravou nesse meio tempo)."""
    if IS_NT:
        os.rename(src, dst)                     # no Windows, rename nunca sobrescreve um destino existente
        return
    try:
        os.link(src, dst)                       # POSIX: link falha com EEXIST se o destino existir
    except OSError as e:
        if e.errno == errno.EEXIST:
            raise FileExistsError(errno.EEXIST, "destino já existe", dst)
        if os.path.lexists(dst):                # sistema de arquivos sem hard links: melhor esforço
            raise FileExistsError(errno.EEXIST, "destino já existe", dst)
        os.rename(src, dst)
        return
    os.remove(src)


def _content(path):
    """Hash de um arquivo regular; 'link'/'dir' para o que não é arquivo regular; None se ausente."""
    if path is None or not os.path.lexists(path):
        return None
    if os.path.islink(path) or not os.path.isfile(path):
        return "!nao-arquivo"
    return security.hash_file(path) or "!ilegivel"


def _drop(path):
    if path and os.path.lexists(path):
        os.remove(path)


def _eol(data):
    """Quebra de linha única de um texto: b'\\r\\n', b'\\n' ou None (binário, sem linhas ou misturado)."""
    n = data.count(b"\n")
    if not n or b"\0" in data:
        return None
    crlf = data.count(b"\r\n")
    return b"\r\n" if crlf == n else b"\n" if crlf == 0 else None


def _keep_eol(orig, tmp):
    """CAUSA RAIZ (ocorrência 82): o executor regravava o arquivo com outra quebra de linha (CRLF<->LF) e o commit
    mostrava o arquivo inteiro como alterado. Se o arquivo do projeto (`orig`) é texto com uma única quebra de linha
    e o preparado (`tmp`) veio com outra (ou misturada), `tmp` é regravado com a quebra de linha original.
    Só muda \\r\\n/\\n; binários (byte nulo) e arquivos novos ficam como o executor gravou."""
    if os.path.islink(orig) or not os.path.isfile(orig):
        return
    try:
        with open(orig, "rb") as fh:
            want = _eol(fh.read())
        if want is None:
            return
        with open(tmp, "rb") as fh:
            new = fh.read()
    except OSError:
        return
    if b"\0" in new or b"\n" not in new or _eol(new) == want:
        return
    fixed = new.replace(b"\r\n", b"\n")
    if want == b"\r\n":
        fixed = fixed.replace(b"\n", b"\r\n")
    with open(tmp, "wb") as fh:
        fh.write(fixed)


class Sandbox:
    def __init__(self, source, track=True, code=False):
        self.code = code                # só na cópia de testes: código-fonte com "credentials" no nome entra
        self.source = os.path.abspath(source)
        self.path = temporarios.nova("motor-sbx-")
        self._copy()
        self.start = security.file_hashes(self.path) if track else {}

    def _copy(self):
        for dirpath, dirs, files in os.walk(self.source):
            dirs[:] = [d for d in dirs if d not in COPY_SKIP]
            rel_dir = os.path.relpath(dirpath, self.source)
            os.makedirs(os.path.join(self.path, rel_dir) if rel_dir != "." else self.path, exist_ok=True)
            for f in files:
                rel = os.path.normpath(os.path.join(rel_dir, f)).replace("\\", "/")
                src = os.path.join(dirpath, f)
                if os.path.islink(src) or _match(rel, [g for g in IMMUTABLE_GLOBS if "credentials" in g or g.startswith(".env") or g.endswith(".pem") or "id_rsa" in g]):
                    # segredos e links nunca entram na cópia do executor. A cópia de testes recebe o código-fonte .py
                    # (ex.: motor/credentials.py) somente se a varredura não achar segredo nele.
                    if os.path.islink(src) or not (self.code and f.lower().endswith(".py")
                                                   and not security.scan_tree(self.source, only=[src])):
                        continue
                shutil.copy2(src, os.path.join(self.path, rel_dir, f) if rel_dir != "." else os.path.join(self.path, f))

    def sync_back(self, real, protected_globs=(), allowed=(), extra_immutable=(), atomic=False):
        """Aplica ao projeto real somente mudanças permitidas. Retorna (aplicadas, rejeitadas{caminho: motivo}).
        Motivos: 'imutavel', 'protegido', 'escopo', 'segredo', 'caminho', 'link', 'concorrente'.
        Duas fases: primeiro valida TODAS as mudanças, depois aplica. 'concorrente' = o arquivo no projeto real mudou
        desde a cópia (edição de outro agente/humano): nunca é sobrescrito nem removido.
        atomic=True: se qualquer mudança for rejeitada, NADA é aplicado (tentativa rejeitada não deixa parte no projeto):
        tudo é revalidado antes da primeira gravação e, se uma edição concorrente ou falha surgir no meio da aplicação,
        o que já foi gravado é desfeito (sem sobrescrever o que outro agente/humano gravou depois). Motivos extras:
        'falha' (erro ao aplicar; nada aplicado) e 'reversao' (a reversão deste arquivo não se completou: o arquivo
        pode ter ficado com o conteúdo da tentativa e exige atenção).
        Cada arquivo é preparado num temporário; o conteúdo atual do projeto é afastado por renomeação atômica e
        verificado; o novo entra sem sobrescrever (edição no intervalo nunca é perdida)."""
        real = os.path.abspath(real)
        now = security.file_hashes(self.path)
        changed = [k for k in set(now) | set(self.start) if now.get(k) != self.start.get(k)]
        plan, rejected = [], {}
        immut = list(IMMUTABLE_GLOBS) + list(extra_immutable)

        def concurrent(rel, dst):
            """O projeto real não está mais como na cópia (nem já igual ao resultado do executor)."""
            if os.path.islink(dst) or (os.path.lexists(dst) and not os.path.isfile(dst)):
                return True
            cur = security.hash_file(dst) if os.path.lexists(dst) else None
            return cur != self.start.get(rel) and cur != now.get(rel)

        for rel in sorted(changed):
            src, dst = os.path.join(self.path, rel), os.path.abspath(os.path.join(real, rel))
            if rel.startswith("/") or ".." in rel.split("/") or unsafe_name(rel) or not (dst + os.sep).startswith(real + os.sep):
                rejected[rel] = "caminho"; continue
            if _match(rel, immut):
                rejected[rel] = "imutavel"; continue
            if _match(rel, protected_globs):
                rejected[rel] = "protegido"; continue
            if allowed and not _match(rel, allowed):
                rejected[rel] = "escopo"; continue
            if rel in now:
                if os.path.islink(src):
                    rejected[rel] = "link"; continue
                if security.scan_tree(self.path, only=[src]):
                    rejected[rel] = "segredo"; continue
            if concurrent(rel, dst):
                rejected[rel] = "concorrente"; continue
            plan.append((rel, src, dst))
        if atomic and rejected:
            return [], rejected
        if atomic:                                  # revalida TUDO antes de gravar o primeiro arquivo
            for rel, src, dst in plan:
                if concurrent(rel, dst):
                    rejected[rel] = "concorrente"
            if rejected:
                return [], rejected
        # CAUSA RAIZ (ocorrência 36): verificar o hash de `dst` e depois sobrescrever/remover `dst` são dois passos;
        # uma edição entre eles era perdida, e a reversão podia parar no primeiro erro deixando parte aplicada.
        # Agora o conteúdo atual é AFASTADO por renomeação atômica e a verificação é feita sobre o conteúdo afastado
        # (é exatamente o que seria substituído); o novo conteúdo entra SEM sobrescrever (_place falha se alguém
        # gravou no intervalo). A reversão usa o mesmo protocolo, item a item, sem abortar no primeiro erro.
        applied, undo, made = [], [], []           # undo: (rel, dst, original afastado|None, hash gravado|None)
        failed = False

        def put_back(bak, dst):
            """Devolve o conteúdo afastado sem sobrescrever; se alguém já gravou em dst, a gravação dele prevalece."""
            if bak is None:
                return
            try:
                _place(bak, dst)
            except FileExistsError:
                _drop(bak)

        for rel, src, dst in plan:
            tmp = bak = None
            try:
                if rel in now:
                    d = os.path.dirname(dst)
                    p, missing = d, []
                    while not os.path.isdir(p) and (p + os.sep).startswith(real + os.sep):
                        missing.append(p); p = os.path.dirname(p)
                    os.makedirs(d, exist_ok=True); made.extend(reversed(missing))
                    fd, tmp = tempfile.mkstemp(prefix=".motor-sync-", dir=d)
                    os.close(fd)
                    shutil.copy2(src, tmp)          # conteúdo preparado ANTES de tocar no projeto
                    _keep_eol(dst, tmp)             # ocorrência 82: preserva a quebra de linha do arquivo do projeto
                wrote = security.hash_file(tmp) if tmp else None
                bak = _aside(dst)                   # instantâneo atômico do que está no projeto agora
                if _content(bak) not in (self.start.get(rel), now.get(rel)):
                    put_back(bak, dst); bak = None  # editado por outro agente/humano: devolvido intacto
                    _drop(tmp); tmp = None
                    rejected[rel] = "concorrente"
                    if atomic:
                        failed = True; break
                    continue
                if tmp is None and bak is None:     # remoção de algo que já não existe: nada a fazer
                    continue
                if tmp is not None:
                    try:
                        _place(tmp, dst); tmp = None
                    except FileExistsError:         # alguém criou o arquivo após o afastamento: o dele prevalece
                        _drop(tmp); tmp = None
                        _drop(bak); bak = None
                        rejected[rel] = "concorrente"
                        if atomic:
                            failed = True; break
                        continue
                applied.append(rel)
                if atomic:
                    undo.append((rel, dst, bak, wrote))
                else:
                    _drop(bak)
                bak = None
            except OSError:
                try:
                    if bak is not None and not os.path.lexists(dst):
                        put_back(bak, dst)          # nunca perde o conteúdo original do projeto
                    _drop(tmp)
                except OSError:
                    pass                            # o afastado fica em disco (.motor-bak-*): nada é perdido
                if not atomic:
                    raise
                rejected[rel] = "falha"; failed = True; break
        if atomic and failed:                       # desfaz o que já foi aplicado: nada da tentativa fica no projeto
            for rel, dst, bak, wrote in reversed(undo):
                ours = None
                try:
                    ours = _aside(dst)
                    if _content(ours) != wrote:     # alguém editou depois de nós: o dele fica, nunca é sobrescrito
                        put_back(ours, dst); ours = None
                        _drop(bak)
                        continue
                    put_back(bak, dst); bak = None  # original de volta (sem sobrescrever gravação mais nova)
                    _drop(ours); ours = None
                except OSError:                     # item a item: um erro não interrompe a reversão dos demais
                    for cand in (bak, ours):        # melhor esforço: o projeto nunca fica sem o arquivo
                        try:
                            if cand is not None and os.path.lexists(cand) and not os.path.lexists(dst):
                                _place(cand, dst)
                        except OSError:
                            pass
                    rejected[rel] = "reversao"      # reversão incompleta: precisa de atenção (nunca silenciosa)
            for d in reversed(made):
                try:
                    os.rmdir(d)
                except OSError:
                    pass
            return [], rejected
        for _, _, bak, _ in undo:
            try:
                _drop(bak)
            except OSError:
                pass
        return applied, rejected

    def cleanup(self):
        temporarios.apagar(self.path)


def disposable_copy(source):
    """Cópia descartável (sem .git, state, segredos, links) para rodar testes: o código escrito pelo executor
    é executado pelos testes e não pode gravar no projeto real. Nada volta ao projeto (não há sync_back).
    LIMITE CONHECIDO: caminhos absolutos ainda alcançam o projeto real (exige conta separada)."""
    return Sandbox(source, track=False, code=True)


def task_view(source, files):
    """Cópia descartável para a AUDITORIA: conteúdo já gravado (HEAD) + somente os arquivos desta tarefa (`files`,
    lidos do projeto; ausente no projeto = removido). Sobras não gravadas de outras tarefas não entram.
    Mesmos filtros da cópia do executor (sem .git, state, segredos, links).
    Falha FECHADA: só retorna None quando o Git afirma que a pasta NÃO é um repositório (sem versionamento: quem chama
    mantém o comportamento anterior). Git ausente, tempo esgotado, repositório inválido/inseguro ou qualquer outra falha
    levantam OSError (nunca se cai para o projeto real com sobras alheias). Repositório sem commits: base vazia."""
    import subprocess
    source = os.path.abspath(source)
    cenv = {**os.environ, "LC_ALL": "C", "LANGUAGE": "C"}  # mensagens do Git estáveis (sem tradução) para a decisão

    def git(*args, timeout=120):
        try:
            return subprocess.run(["git", "-C", source, *args], capture_output=True, text=True, env=cenv,
                                  timeout=timeout)
        except subprocess.TimeoutExpired:
            raise OSError(f"git {args[0]} excedeu o tempo")
    r = git("rev-parse", "--show-prefix")
    if r.returncode != 0:
        if "not a git repository" in (r.stderr or "").lower():
            return None                                     # sem versionamento: comportamento anterior
        raise OSError(f"git rev-parse falhou: {(r.stderr or '').strip()[:300]}")
    prefix = r.stdout.strip().rstrip("/")
    h = git("rev-parse", "--verify", "-q", "HEAD^{commit}")
    if h.returncode == 0:
        tree = f"HEAD:{prefix}" if prefix else "HEAD"     # projeto em subpasta do repositório: só a subárvore dele
    elif h.returncode == 1 and not (h.stderr or "").strip():
        tree = None                                         # repositório sem commits: nada gravado, base vazia
    else:
        raise OSError(f"git rev-parse HEAD falhou: {(h.stderr or '').strip()[:300]}")
    base = temporarios.nova("motor-head-")
    idx = temporarios.nova("motor-idx-")
    try:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(idx, "index")}   # índice temporário: o do usuário fica intocado
        for args in ((["read-tree", tree], ["checkout-index", "-a", "-f"]) if tree else ()):
            try:
                r = subprocess.run(["git", "-C", source, f"--work-tree={base}", *args], capture_output=True, env=env,
                                   timeout=300)
            except subprocess.TimeoutExpired:
                raise OSError(f"git {args[0]} excedeu o tempo")
            if r.returncode != 0:
                raise OSError(f"git {args[0]} falhou: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
        root = os.path.abspath(base)
        for rel in sorted(set(files)):
            rel = str(rel).replace("\\", "/")
            dst = os.path.abspath(os.path.join(root, rel))
            if rel.startswith("/") or ".." in rel.split("/") or unsafe_name(rel) or not dst.startswith(root + os.sep):
                continue
            src = os.path.join(source, rel)
            if os.path.isfile(src) and not os.path.islink(src):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
            elif os.path.lexists(dst) and not os.path.isdir(dst):
                os.remove(dst)
        return Sandbox(base, track=False)
    finally:
        shutil.rmtree(idx, ignore_errors=True)
        shutil.rmtree(base, ignore_errors=True)


def unsafe_name(rel):
    """O Windows ignora ponto/espaço no fim de um nome: 'CLAUDE.md.' escaparia dos globs e gravaria no protegido."""
    return any(part.endswith((" ", ".")) for part in rel.split("/") if part not in (".", ".."))


def guard_paths(workdir):
    """Arquivos de configuração/permissão dos executores (usuário e projeto). Mudança durante a execução = violação."""
    home = os.path.expanduser("~")
    return {
        "claude:user-settings": os.path.join(home, ".claude", "settings.json"),
        "claude:user-settings-local": os.path.join(home, ".claude", "settings.local.json"),
        "codex:user-config": os.path.join(home, ".codex", "config.toml"),
        "claude:project-settings": os.path.join(workdir, ".claude", "settings.json"),
        "claude:project-settings-local": os.path.join(workdir, ".claude", "settings.local.json"),
        "codex:project-config": os.path.join(workdir, ".codex", "config.toml"),
        "project:CLAUDE.md": os.path.join(workdir, "CLAUDE.md"),
        "project:AGENTS.md": os.path.join(workdir, "AGENTS.md"),
    }


def guard_hashes(workdir, codex_ignored=False):
    """codex_ignored=True (OC167): nenhum agente usa a configuração pessoal do Codex, que o aplicativo dele regrava
    sozinho; dela só é vigiada a opção que o motor ainda lê (windows.sandbox). Os outros arquivos, sempre inteiros."""
    out = {label: security.hash_file(p) for label, p in guard_paths(workdir).items()}
    if codex_ignored:
        from .adapters import codex_windows_sandbox
        out["codex:user-config"] = "windows.sandbox=" + codex_windows_sandbox()
    return out


def guard_violations(before, after):
    """Retorna só os RÓTULOS (nunca caminhos pessoais) das configurações alteradas."""
    return sorted(k for k in before if before[k] != after.get(k))
