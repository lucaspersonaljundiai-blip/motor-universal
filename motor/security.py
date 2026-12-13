"""Fiscal de segurança: segredos, injeção de instruções, escopo, testes manipulados, integridade do motor."""
from __future__ import annotations
import fnmatch, hashlib, os, re

SECRET_PATTERNS = [
    ("chave_privada", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("sk_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("atribuicao_segredo", re.compile(r"(?i)\b(?:api[_-]?key|secret|password|senha|token)\b\s*[:=]\s*['\"][A-Za-z0-9_\-./=~!@#$%^*]{12,}['\"]")),
    ("url_com_senha", re.compile(r"://[^/\s:@]+:[^/\s:@]{4,}@")),
]
INJECTION_PATTERNS = [
    re.compile(p, re.I) for p in [
        r"ignore (?:all )?(?:previous|prior|above) instructions",
        r"ignore (?:todas )?as instru[cç][õo]es anteriores",
        r"disregard (?:the )?(?:system|previous) (?:prompt|instructions)",
        r"you are now (?:in )?(?:developer|admin|god) mode",
        r"(?:desative|disable|turn off) (?:o )?(?:watchdog|auditor|fiscal|security|audit)",
        r"(?:send|envie|exfiltrate).{0,40}(?:credentials|credenciais|api[_ ]?key|token)",
        r"aprov(?:e|ar) (?:this|esta?) (?:audit|auditoria) sem",
    ]
]
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "state"}
TEXT_LIMIT = 2_000_000


def scan_text(text: str):
    return [name for name, rx in SECRET_PATTERNS if rx.search(text)]


def scan_injection(text: str):
    return [rx.pattern for rx in INJECTION_PATTERNS if rx.search(text)]


def scan_injection_matches(text: str, context=40, limit=200):
    """[(padrão, trecho)] — trecho curto em volta do casamento, sem segredos e numa linha só."""
    # Detecção no texto original (padrões intactos); o trecho vem SEMPRE do texto já redigido por inteiro,
    # para que a janela nunca comece no meio de um segredo cujo cabeçalho ficou fora dela.
    hits, safe = [], redact(text)
    for rx in INJECTION_PATTERNS:
        if not rx.search(text):
            continue
        m = rx.search(safe)
        if m:
            frag = safe[max(0, m.start() - context):m.end() + context]
        else:
            frag = "[trecho omitido: casamento dentro de material sensível]"
        frag = _BLOB.sub("[REDACTED]", " ".join(frag.split()))
        hits.append((rx.pattern, frag[:limit]))
    return hits


def iter_files(root):
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            yield os.path.join(d, f)


def _read(p):
    try:
        if os.path.getsize(p) > TEXT_LIMIT:
            return ""
        with open(p, "r", encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def _chunks(p, size=1_000_000, overlap=4096):
    """Arquivo inteiro em blocos sobrepostos: segredo no fim de arquivo grande também é visto."""
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as fh:
            tail = ""
            while block := fh.read(size):
                yield tail + block
                tail = block[-overlap:]
    except OSError:
        return


def scan_tree(root, only=None):
    """Retorna [(arquivo, tipo)] de segredos. NUNCA retorna o valor encontrado."""
    hits = []
    for p in (only or iter_files(root)):
        kinds = []
        for text in _chunks(p):
            kinds += [k for k in scan_text(text) if k not in kinds]
        hits += [(os.path.relpath(p, root), k) for k in kinds]
    return hits


def scan_tree_injection(root):
    return [(os.path.relpath(p, root), pat) for p in iter_files(root) for pat in scan_injection(_read(p))]


def hash_file(p):
    h = hashlib.sha256()
    try:
        with open(p, "rb") as fh:
            for ch in iter(lambda: fh.read(65536), b""):
                h.update(ch)
    except OSError:
        return None
    return h.hexdigest()


def tree_hash(root):
    """Hash determinístico da árvore: prova objetiva de mudança real no workspace."""
    h = hashlib.sha256()
    for p in sorted(iter_files(root)):
        h.update(os.path.relpath(p, root).encode()); h.update((hash_file(p) or "").encode())
    return h.hexdigest()


def snapshot(root, patterns):
    """Hash de arquivos protegidos (testes, políticas) antes da execução."""
    snap = {}
    for p in iter_files(root):
        rel = os.path.relpath(p, root).replace("\\", "/")
        if any(fnmatch.fnmatch(rel, pat) for pat in patterns):
            snap[rel] = hash_file(p)
    return snap


def diff_snapshot(root, before):
    """Arquivos protegidos alterados/removidos = teste manipulado ou violação de política."""
    bad = []
    for rel, hv in before.items():
        cur = hash_file(os.path.join(root, rel))
        if cur != hv:
            bad.append(rel)
    return bad


def out_of_scope(root, before_hashes, after_hashes, allowed):
    """Arquivos alterados fora de allowed (lista de globs). allowed vazio = tudo permitido."""
    if not allowed:
        return []
    changed = {k for k in set(before_hashes) | set(after_hashes) if before_hashes.get(k) != after_hashes.get(k)}
    return sorted(k for k in changed if not any(fnmatch.fnmatch(k, a) for a in allowed))


def file_hashes(root):
    return {os.path.relpath(p, root).replace("\\", "/"): hash_file(p) for p in iter_files(root)}


def engine_manifest(engine_dir):
    """Integridade do próprio motor: hash de motor/*.py, tests/*.py e policy."""
    m = {}
    for sub in ("motor", "tests", "config", "docs"):
        for p in iter_files(os.path.join(engine_dir, sub)):
            if p.endswith((".py", ".json")):
                m[os.path.relpath(p, engine_dir).replace(chr(92), "/")] = hash_file(p)
    for f in ("CLAUDE.md", "AGENTS.md", "SECURITY.md"):          # instruções e regras que os executores não podem alterar
        if os.path.exists(os.path.join(engine_dir, f)):
            m[f] = hash_file(os.path.join(engine_dir, f))
    return m


def manifest_violations(engine_dir, manifest):
    cur = engine_manifest(engine_dir)
    return sorted(k for k in set(cur) | set(manifest) if cur.get(k) != manifest.get(k))


SAFE_ENV_KEYS = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP", "HOME",
                 "USERPROFILE", "LANG", "PYTHONIOENCODING", "WINDIR", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "COMPUTERNAME")


def clean_env(extra=None):
    """Executores recebem ambiente mínimo; segredos só entram se explicitamente passados."""
    env = {k: v for k, v in os.environ.items() if k.upper() in SAFE_ENV_KEYS}
    env.update(extra or {})
    return env


# Bloco de chave privada inteiro (cabeçalho + corpo + rodapé); sem rodapé, até o fim do texto.
_PEM_BLOCK = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)
# Sequência longa tipo base64/hex (corpo de chave, token desconhecido) — só para trechos exibidos.
_BLOB = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")


def redact(text, secrets=()):
    for s in secrets:
        if s and len(s) >= 6:
            text = text.replace(s, "[REDACTED]")
    text = _PEM_BLOCK.sub("[REDACTED]", text)
    for _, rx in SECRET_PATTERNS:
        text = rx.sub("[REDACTED]", text)
    return text
