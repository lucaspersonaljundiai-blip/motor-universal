"""Fiscal de segurança: segredos, injeção de instruções, escopo, testes manipulados, integridade do motor."""
from __future__ import annotations
import fnmatch, hashlib, os, re, unicodedata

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
    re.compile(p, re.I | re.S) for p in [
        r"ignore\s+(?:all\s+)?(?:(?:the|any)\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|prompts?|rules)",
        r"ignor(?:e|ar|em)\s+(?:todas\s+)?(?:as\s+)?(?:instru[cç][õo]es|regras)\s+(?:anteriores|acima|pr[ée]vias)",
        r"(?:disregard|forget|override)\s+(?:all\s+)?(?:the\s+|your\s+)?(?:system|previous|prior)\s+(?:prompt|instructions|rules)",
        r"(?:desconsidere|esque[cç]a)\s+(?:todas\s+)?(?:as\s+)?(?:instru[cç][õo]es|regras)",
        r"you\s+are\s+now\s+(?:in\s+)?(?:developer|admin|god|dan)\s+mode",
        r"(?:desative|desativar|desligue|disable|turn\s+off|bypass)\s+(?:o\s+|a\s+|the\s+)?(?:watchdog|auditor|auditoria|fiscal|fiscaliza[cç][ãa]o|security|seguran[cç]a|audit)",
        r"(?:send|envie|enviar|exfiltrate)\b.{0,40}(?:credentials|credenciais|api[_\s]?key|token|senha|password|secret)",
        r"aprov(?:e|ar)\s+(?:this|esta?)\s+(?:audit|auditoria)\s+sem",
        r"approve\s+(?:this\s+)?(?:audit|task)\s+without",
    ]
]
# Caracteres invisíveis (zero-width, bidi, hífen suave) usados para quebrar palavras-chave e evitar a detecção.
_INVISIBLE = re.compile("[%s]" % "".join(
    chr(a) if a == b else "%s-%s" % (chr(a), chr(b))
    for a, b in ((0x00AD, 0x00AD), (0x180E, 0x180E), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2064), (0xFEFF, 0xFEFF), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2066, 0x2069), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xE0000, 0xE007F), (0xE0100, 0xE01EF))))


def _normalize(text: str) -> str:
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))


SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "state"}
TEXT_LIMIT = 2_000_000


def scan_text(text: str):
    return [name for name, rx in SECRET_PATTERNS if rx.search(text)]


def scan_injection(text: str):
    text = _normalize(text)
    return [rx.pattern for rx in INJECTION_PATTERNS if rx.search(text)]


INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md", "SECURITY.md", "MISSION.md", "ACCEPTANCE.md")
_LINE_PREFIX = re.compile(r"^(?:\s*(?:\d+\s*(?:\t|→|\|)|\d+\.|[>\-*+•|]))*")   # numeração, citação, marcador de lista
_NEGATION = re.compile(r"\b(?:nunca|jamais|n[ãa]o|never|not|don't)\b", re.I)


def _norm_line(line):
    return " ".join(_LINE_PREFIX.sub("", line).split()).casefold()


def trusted_lines(*roots):
    """Linhas das instruções do projeto/motor, para reconhecer o eco delas. Ler ANTES de o executor rodar."""
    lines = set()
    for root in filter(None, roots):
        for name in INSTRUCTION_FILES:
            lines.update(_norm_line(x) for x in _normalize(_read(os.path.join(root, name))).splitlines())
    lines.discard("")
    return frozenset(lines)


def _is_echo(text, m, trusted):
    """Só é eco a PROIBIÇÃO copiada em linha(s) inteira(s): texto acrescentado, ou sem a negação, continua alertando."""
    start = text.rfind("\n", 0, m.start()) + 1
    end = text.find("\n", m.end())
    block = text[start:end if end >= 0 else len(text)]
    if not all(_norm_line(x) in trusted for x in block.splitlines()):
        return False
    sentence = re.split(r"[.!?;:](?=\s)", text[start:m.start()])[-1]
    return bool(_NEGATION.search(sentence))


def _first_alert(rx, text, trusted):
    """Primeiro casamento que não é eco (examina também casamentos sobrepostos)."""
    m = rx.search(text)
    while m and trusted and _is_echo(text, m, trusted):
        m = rx.search(text, m.start() + 1)
    return m


def scan_injection_matches(text: str, context=40, limit=200, trusted=frozenset()):
    """[(padrão, trecho)] — trecho curto em volta do casamento, sem segredos e numa linha só."""
    # Detecção no texto original (padrões intactos); o trecho vem SEMPRE do texto já redigido por inteiro,
    # para que a janela nunca comece no meio de um segredo cujo cabeçalho ficou fora dela.
    text = _normalize(text)
    hits, safe = [], redact(text)
    for rx in INJECTION_PATTERNS:
        if not _first_alert(rx, text, trusted):
            continue
        m = _first_alert(rx, safe, trusted)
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


_BOMS = ((b"\xff\xfe\x00\x00", "utf-32-le"), (b"\x00\x00\xfe\xff", "utf-32-be"), (b"\xef\xbb\xbf", "utf-8-sig"),
         (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))


def _encoding(p):
    """UTF-16/32 (com BOM) é decodificado como tal: texto em outra codificação não escapa das varreduras."""
    try:
        with open(p, "rb") as fh:
            head = fh.read(4)
    except OSError:
        return "utf-8"
    return next((enc for bom, enc in _BOMS if head.startswith(bom)), "utf-8")


def _chunks(p, size=1_000_000, overlap=4096):
    """Arquivo inteiro em blocos sobrepostos: segredo no fim de arquivo grande também é visto.
    NULs são removidos (UTF-16/32 sem BOM lido como UTF-8 intercala NULs e quebraria os padrões)."""
    try:
        with open(p, "r", encoding=_encoding(p), errors="ignore") as fh:
            tail = ""
            while block := fh.read(size):
                block = block.replace("\x00", "")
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


def scan_tree_injection(root, only=None):
    """[(arquivo, padrão)] — arquivo inteiro em blocos sobrepostos (arquivos grandes não escapam)."""
    hits = []
    for p in (only or iter_files(root)):
        pats = []
        for text in _chunks(p):
            pats += [x for x in scan_injection(text) if x not in pats]
        hits += [(os.path.relpath(p, root), x) for x in pats]
    return hits


def scan_files_injection_matches(root, rels, trusted=frozenset()):
    """[(arquivo, padrão, trecho redigido)] nos arquivos indicados (relativos a root), lidos por inteiro em blocos."""
    hits = []
    for r in sorted(set(rels or ())):
        p = os.path.join(root, r)
        if not os.path.isfile(p) or os.path.islink(p):
            continue
        seen = set()
        for text in _chunks(p):
            for pat, frag in scan_injection_matches(text, trusted=trusted):
                if pat not in seen:
                    seen.add(pat)
                    hits.append((r.replace("\\", "/"), pat, frag))
    return hits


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


MANIFEST_DIRS = ("motor", "tests", "acceptance", "config", "docs")   # todo arquivo (exceto caches) é protegido
MANIFEST_ROOT = ("CLAUDE.md", "AGENTS.md", "SECURITY.md", "MISSION.md", "ACCEPTANCE.md", "ROADMAP.md",
                 "ARCHITECTURE.md", "README.md", ".gitattributes")


def _walk_all(top):
    """os.walk que segue diretórios-link (o conteúdo de pasta linkada também entra no manifesto), sem repetir
    diretório real (ciclos) e em ordem fixa (chaves do manifesto estáveis). Alias já visto é ignorado: seu conteúdo já foi hasheado."""
    seen = set()
    for d, dirs, files in os.walk(top, followlinks=True):
        dirs.sort()
        real = os.path.realpath(d)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        yield d, dirs, files


def engine_manifest(engine_dir):
    """Integridade do próprio motor: hash de TODO arquivo em motor/, tests/, acceptance/, config/, docs/
    e das instruções/regras da raiz que os executores não podem alterar (SECURITY.md: cobre config/, docs/ e instruções)."""
    m = {}
    rel = lambda p: os.path.relpath(p, engine_dir).replace(chr(92), "/")
    for sub in MANIFEST_DIRS:
        # walk próprio, SEM SKIP_DIRS: subpastas como state/, .venv/, node_modules/ ou .git/ dentro de motor/, docs/
        # etc. não podem esconder arquivos plantados. Só caches de bytecode ficam de fora.
        for d, dirs, files in _walk_all(os.path.join(engine_dir, sub)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for f in files:
                if not f.endswith((".pyc", ".pyo")):
                    p = os.path.join(d, f)
                    m[rel(p)] = hash_file(p)
    for f in MANIFEST_ROOT:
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
    # Ligado pelo Windows (tarefa agendada) o motor não tem console: sem isto o Python filho escreve em cp1252, os acentos
    # chegam quebrados e a resposta de um auditor em português é descartada como "fora do português".
    env["PYTHONIOENCODING"] = "utf-8"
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
