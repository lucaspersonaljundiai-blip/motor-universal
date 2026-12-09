"""Política de permissões consolidada (proposta -> aprovação humana única -> reutilização enquanto válida).
O motor NUNCA instala nem aprova a política: só valida, calcula o hash e registra o pedido. A aprovação é humana
(approve_policy chamada por CLI/painel autenticado) e vale somente para aquele hash; qualquer mudança invalida."""
from __future__ import annotations
import hashlib, json, re

from . import issues

BARE_TOOLS = {"Bash", "Edit", "Write", "Read", "WebFetch", "WebSearch", "PowerShell", "NotebookEdit"}
LOOSE_BASH = re.compile(r"^Bash\((?:\*|:\*|(?:py|python|python3|node|npm|npx|git|pwsh|powershell|cmd|bash|sh|curl|wget|pip)(?:\s*:?\*)?)\)$")
ALLOWED_KEYS = {"allow", "deny", "ask"}


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def sha(policy) -> str:
    return hashlib.sha256(json.dumps(policy, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def file_sha(path) -> str:
    """SHA-256 dos BYTES do arquivo: é o hash que Lucas confere com `sha256sum`/`Get-FileHash`."""
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def validate(policy):
    """Retorna a lista de violações (vazia = política aceitável: restrita ao repositório, sem bypass)."""
    v = []
    if set(policy) != {"permissions"}:
        v.append("chaves de topo devem ser apenas 'permissions' (sem defaultMode/bypass/diretórios extras)")
    perms = policy.get("permissions", {})
    for k in perms:
        if k not in ALLOWED_KEYS:
            v.append(f"chave de permissions não permitida: {k}")
    allow, deny = perms.get("allow", []), perms.get("deny", [])
    for r in allow:
        if r in BARE_TOOLS:
            v.append(f"permissão irrestrita: {r}")
        if LOOSE_BASH.match(r):
            v.append(f"Bash amplo demais: {r}")
        if re.search(r"(\.\.|~|^[A-Za-z]+\([A-Za-z]:|^[A-Za-z]+\(/)", r):
            v.append(f"caminho fora do repositório: {r}")
        if "git push" in r and r != "Bash(git push origin motor/work)":
            v.append(f"push só é permitido para origin motor/work: {r}")
        if re.search(r"(?i)pip |npm |npx ", r):
            v.append(f"instalação direta proibida (use 'py -m motor.cli deps', que valida a allowlist): {r}")
        if re.search(r"^Edit\(\./(?:config|\.claude|\.codex)", r) or r in ("Edit(./CLAUDE.md)", "Edit(./AGENTS.md)", "Edit(./SECURITY.md)"):
            v.append(f"executor não pode editar suas permissões/configuração: {r}")
        if re.search(r"(?i)bypass|dangerously|--no-verify", r):
            v.append(f"proteção desativada: {r}")
    for need in ("Bash(git push origin main:*)", "Bash(git push --force:*)", "Edit(./.claude/**)", "Edit(./.codex/**)",
                 "Edit(./config/**)", "Edit(./CLAUDE.md)", "Edit(./AGENTS.md)", "Edit(./SECURITY.md)",
                 "Bash(py -m pip:*)", "Bash(pip install:*)", "Bash(git commit --no-verify:*)", "Bash(git push --no-verify:*)"):
        if need not in deny:
            v.append(f"deny obrigatório ausente: {need}")
    return v


def status(db, path):
    """'pendente' | 'aprovada' | 'invalidada' (aprovada para outro hash) | 'invalida' (reprovada no validador)."""
    p = load(path)
    if validate(p):
        return "invalida"
    approved = db.get_ctl("policy_approved_sha")
    if not approved:
        return "pendente"
    return "aprovada" if approved == file_sha(path) else "invalidada"


def propose(db, path):
    """Registra UM pedido consolidado de aprovação (deduplicado) com o hash da política."""
    p = load(path); bad = validate(p)
    if bad:
        raise ValueError(f"política inválida: {bad}")
    return issues.request_human(db, "permissoes", f"Aprovar política de permissões sha256={file_sha(path)} ({path})",
                                "regras allow alteram permissões do ambiente: só Lucas pode aprovar, uma única vez; vale enquanto o hash não mudar")


def approve_policy(db, path, by="lucas"):
    """Ação HUMANA. Recusa política que não passa no validador."""
    p = load(path); bad = validate(p)
    if bad:
        raise ValueError(f"política inválida: {bad}")
    db.set_ctl("policy_approved_sha", file_sha(path)); db.set_ctl("policy_approved_by", by)
    db.event("policy_approved", None, sha=file_sha(path)[:16], by=by)
