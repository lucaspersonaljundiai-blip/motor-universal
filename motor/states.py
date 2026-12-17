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
         r"(?i)credit balance (?:is )?too low", r"(?i)insufficient (?:credits|quota|balance)", r"(?i)\bHTTP (?:402|429)\b", r"(?i)too many requests"]


def is_quota(text, compiled=None):
    """Executor/auditor sem cota agora: indisponível temporariamente (não é falha de código)."""
    return any(__import__("re").search(p, text) for p in QUOTA)


# Queda de conexão com o serviço da IA (Codex: "workspace routing discovery failed" / "Reconnecting"; Claude: sem resposta).
# Como a cota: o agente fica indisponível por um tempo e a tentativa NÃO é gasta (não é falha de código).
CONNECTION = [r"(?i)workspace routing discovery failed", r"(?i)\breconnecting\b", r"(?i)stream (?:disconnected|closed)",
              r"(?i)connection (?:refused|reset|lost|error|closed|timed out)", r"(?i)\b(?:econnreset|econnrefused|enotfound|etimedout|eai_again)\b",
              r"(?i)network (?:error|unreachable)", r"(?i)fetch failed", r"(?i)socket hang up", r"(?i)falha de conex[aã]o", r"(?i)\bHTTP 5\d\d\b"]


def is_connection(text):
    """Serviço da IA inacessível por rede/conexão: indisponível temporariamente (não é falha de código)."""
    return any(re.search(p, text) for p in CONNECTION)


def classify_text(text, compiled):
    """'autenticacao' ou 'permissao' se a linha casar; senão None. Autenticação tem precedência."""
    for k in ("autenticacao", "permissao"):
        if any(rx.search(text) for rx in compiled.get(k, [])):
            return k
    return None
