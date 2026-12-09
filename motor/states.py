"""Os 5 estados de uma operação, independentes de projeto (padrões configuráveis em cfg['patterns']).
em_andamento | paralisacao | permissao | autenticacao | sem_progresso"""
import re

STATES = ("em_andamento", "paralisacao", "permissao", "autenticacao", "sem_progresso")
DEFAULT_PATTERNS = {
    "permissao": [r"(?i)do you want to proceed\?", r"(?i)\(y/n\)", r"(?i)requires? (?:your )?approval",
                  r"(?i)allow (?:this|claude|the agent) to", r"(?i)permission (?:required|needed|denied by user)",
                  r"(?i)aguardando (?:sua )?(?:permiss|autoriza)"],
    "autenticacao": [r"(?i)not logged in", r"(?i)please run\s+/?login", r"(?i)invalid api key",
                     r"(?i)authentication (?:failed|error|required)", r"(?i)401 unauthorized",
                     r"(?i)credencial(?:is)? (?:inv[aá]lida|ausente|expirad)", r"(?i)token (?:expired|expirado)"],
}


def compile_patterns(extra=None):
    """Mescla padrões do projeto (cfg['patterns']) aos padrões padrão. Reutilizável em qualquer projeto."""
    out = {k: list(v) for k, v in DEFAULT_PATTERNS.items()}
    for k, v in (extra or {}).items():
        out.setdefault(k, []).extend(v)
    return {k: [re.compile(p) for p in v] for k, v in out.items()}


QUOTA = [r"(?i)usage limit", r"(?i)rate[ _-]?limit", r"(?i)quota (?:exceeded|exhausted)",
         r"(?i)credit balance (?:is )?too low", r"(?i)insufficient (?:credits|quota)", r"(?i)too many requests"]


def is_quota(text, compiled=None):
    """Executor/auditor sem cota agora: indisponível temporariamente (não é falha de código)."""
    return any(__import__("re").search(p, text) for p in QUOTA)


def classify_text(text, compiled):
    """'autenticacao' ou 'permissao' se a linha casar; senão None. Autenticação tem precedência."""
    for k in ("autenticacao", "permissao"):
        if any(rx.search(text) for rx in compiled.get(k, [])):
            return k
    return None
