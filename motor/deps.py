"""Validação de dependências ANTES de instalar. Só instala o que está em allowlist, fixado (==), sem URL/VCS/caminho/índice
alternativo, sem possível typosquatting. A instalação usa --only-binary (nunca executa setup.py de terceiros)."""
from __future__ import annotations
import fnmatch, json, re, subprocess, sys

LINE = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<ver>[A-Za-z0-9][A-Za-z0-9.!+_-]*)(?P<hashes>(?:\s+--hash=sha256:[0-9a-f]{64})*)\s*(?:;.*)?$")


class DepsError(Exception):
    pass


def norm(n):
    return re.sub(r"[-_.]+", "-", n).lower()


def _dist(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def load_allow(path):
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    return {norm(k): v for k, v in d.get("allow", {}).items()}, bool(d.get("require_hashes"))


def validate(req_path, allow_path):
    """Lista de problemas (vazia = pode instalar)."""
    allow, need_hash = load_allow(allow_path)
    problems, entries = [], []
    with open(req_path, encoding="utf-8") as fh:
        for n, raw in enumerate(fh, 1):
            line = raw.split(" #")[0].strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("-") or "://" in line or "@" in line.split(";")[0] or line.startswith((".", "/", "~")) or "\\" in line:
                problems.append(f"linha {n}: opção/URL/VCS/caminho não permitido"); continue
            m = LINE.match(line)
            if not m:
                problems.append(f"linha {n}: use exatamente nome==versão (sem faixas nem 'latest')"); continue
            name = norm(m["name"])
            if name not in allow:
                near = [k for k in allow if _dist(name, k) <= 2]
                problems.append(f"linha {n}: pacote fora da allowlist" + (f" (possível typosquatting de {near[0]})" if near else ""))
                continue
            pats = allow[name] or ["*"]
            if not any(fnmatch.fnmatch(m["ver"], p) for p in pats):
                problems.append(f"linha {n}: versão {m['ver']} não autorizada para {name}")
            if need_hash and not m["hashes"].strip():
                problems.append(f"linha {n}: hash obrigatório ausente")
            entries.append((name, m["ver"], bool(m["hashes"].strip())))
    return problems, entries


def install(req_path, allow_path, run=subprocess.run):
    """Valida e só então chama o pip. Retorna o código de saída do pip."""
    problems, entries = validate(req_path, allow_path)
    if problems:
        raise DepsError("; ".join(problems))
    if not entries:
        return 0
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--only-binary=:all:", "--no-deps"]
    if all(e[2] for e in entries):
        cmd.append("--require-hashes")
    return run(cmd + ["-r", req_path]).returncode
