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
import ctypes, fnmatch, os, shutil, tempfile

from . import security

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

LIMIT_ACTIVE_PROCESS, LIMIT_JOB_MEMORY, LIMIT_KILL_ON_CLOSE = 0x8, 0x200, 0x2000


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


class Sandbox:
    def __init__(self, source, track=True, code=False):
        self.code = code                # só na cópia de testes: código-fonte com "credentials" no nome entra
        self.source = os.path.abspath(source)
        self.path = tempfile.mkdtemp(prefix="motor-sbx-")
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

    def sync_back(self, real, protected_globs=(), allowed=(), extra_immutable=()):
        """Aplica ao projeto real somente mudanças permitidas. Retorna (aplicadas, rejeitadas{caminho: motivo}).
        Motivos: 'imutavel', 'protegido', 'escopo', 'segredo', 'caminho', 'link'."""
        real = os.path.abspath(real)
        now = security.file_hashes(self.path)
        changed = [k for k in set(now) | set(self.start) if now.get(k) != self.start.get(k)]
        applied, rejected = [], {}
        immut = list(IMMUTABLE_GLOBS) + list(extra_immutable)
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
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst); applied.append(rel)
            else:                                   # removido pelo executor
                if os.path.exists(dst):
                    os.remove(dst); applied.append(rel)
        return applied, rejected

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


def disposable_copy(source):
    """Cópia descartável (sem .git, state, segredos, links) para rodar testes: o código escrito pelo executor
    é executado pelos testes e não pode gravar no projeto real. Nada volta ao projeto (não há sync_back).
    LIMITE CONHECIDO: caminhos absolutos ainda alcançam o projeto real (exige conta separada)."""
    return Sandbox(source, track=False, code=True)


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


def guard_hashes(workdir):
    return {label: security.hash_file(p) for label, p in guard_paths(workdir).items()}


def guard_violations(before, after):
    """Retorna só os RÓTULOS (nunca caminhos pessoais) das configurações alteradas."""
    return sorted(k for k in before if before[k] != after.get(k))
