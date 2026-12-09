"""Distingue 'sessão aberta ociosa', 'trabalho em andamento' e 'aguardando humano' por EVIDÊNCIAS objetivas
(processos de agentes, horários de escrita em arquivos, commits recentes, pedidos humanos pendentes) — nunca só pelo
estado da sessão (que pode mostrar 'needs_input' enquanto há execução real). Somente leitura."""
from __future__ import annotations
import os, subprocess, time

from . import security

AGENT_PROCS = ("claude.exe", "codex.exe", "python.exe", "pythonw.exe", "node.exe")


def agent_processes():
    """Contagem de processos de agentes/testes ativos (nomes apenas; sem linhas de comando nem caminhos)."""
    if os.name != "nt":
        return {}
    r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace")
    counts = {}
    for line in r.stdout.splitlines():
        name = line.split('","')[0].strip('"').lower()
        if name in AGENT_PROCS:
            counts[name] = counts.get(name, 0) + 1
    return counts


def recent_writes(workdir, window, now=None):
    now = now or time.time(); newest, n = 0.0, 0
    for p in security.iter_files(workdir):
        try:
            m = os.path.getmtime(p)
        except OSError:
            continue
        newest = max(newest, m); n += (now - m) <= window
    return {"arquivos_alterados_na_janela": n, "ultima_escrita_ha_s": round(now - newest) if newest else None}


def last_commit_age(workdir, now=None):
    r = subprocess.run(["git", "-C", workdir, "log", "-1", "--format=%ct"], capture_output=True, text=True)
    return round((now or time.time()) - int(r.stdout.strip())) if r.returncode == 0 and r.stdout.strip() else None


def snapshot(workdir, db=None, window=600, procs=None, now=None):
    now = now or time.time()
    procs = agent_processes() if procs is None else procs
    w = recent_writes(workdir, window, now)
    commit_age = last_commit_age(workdir, now)
    pending = db.rows("SELECT kind FROM approvals WHERE state='pending'") if db is not None else []
    writing = w["arquivos_alterados_na_janela"] > 0
    committing = commit_age is not None and commit_age <= window
    agents = sum(v for k, v in procs.items() if k in ("claude.exe", "codex.exe"))
    if writing or committing:
        state = "trabalho_em_andamento"          # escrita/commit recente é prova de progresso, mesmo que a sessão peça input
    elif agents and not pending:
        state = "trabalho_em_andamento_silencioso"   # agente ativo sem escrita ainda: investigar só após o limite do watchdog
    elif pending:
        state = "aguardando_humano"
    else:
        state = "sessao_aberta_ociosa"
    prog = effective_progress(db, window, now) if db is not None else None
    if state == "trabalho_em_andamento_silencioso" and prog and prog["continuidade"] != "progredindo":
        state = "processo_vivo_sem_progresso_efetivo"   # processo/heartbeat não contam como progresso
    return {"estado": state, "progresso_efetivo": prog, "janela_s": window, **w, "ultimo_commit_ha_s": commit_age, "processos": procs,
            "pedidos_humanos_pendentes": sorted({p["kind"] for p in pending})}


def _age(db, q, now, p=()):
    r = db.one(q, p)
    return round(now - r["t"]) if r and r["t"] else None


def effective_progress(db, window=900, now=None):
    """Progresso EFETIVO = artefatos gravados pelo motor (checkpoint, teste, commit/sync, tentativa concluída), nunca só
    processo vivo ou heartbeat. Devolve idades (s) e, em 'continuidade', se o motor está parado COM trabalho disponível
    (defeito), parado por bloqueio conhecido (espera legítima, sem repetir tentativas) ou sem backlog."""
    from . import planner
    now = now or time.time()
    ages = {
        "checkpoint": _age(db, "SELECT MAX(ts) t FROM events WHERE kind='checkpoint'", now),
        "teste": _age(db, "SELECT MAX(ts) t FROM evidence WHERE kind='testes'", now),
        "commit": _age(db, "SELECT MAX(ts) t FROM evidence WHERE kind='commit'", now),
        "sincronizacao": _age(db, "SELECT MAX(ts) t FROM events WHERE kind='sync_back'", now),
        "tentativa": _age(db, "SELECT MAX(ended) t FROM attempts", now),
    }
    recent = {k: v for k, v in ages.items() if v is not None and v <= window}
    blocks = []
    for k, v in ((r["key"], r["value"]) for r in db.rows("SELECT key,value FROM control WHERE key LIKE 'unavail:%'")):
        try:
            until = float(v)
        except ValueError:
            continue
        if until > now:
            blocks.append({"tipo": "executor_indisponivel", "nome": k.split(":", 1)[1], "retomada_automatica_em_s": round(until - now)})
    for t in db.rows("SELECT key FROM tasks WHERE state='awaiting_audit'"):
        blocks.append({"tipo": "auditoria_independente_pendente", "tarefa": t["key"], "retomada": "automatica quando houver auditor"})
    for a in db.rows("SELECT kind FROM approvals WHERE state='pending'"):
        blocks.append({"tipo": "decisao_humana", "kind": a["kind"]})
    m = db.one("SELECT id FROM missions WHERE state='active' ORDER BY id LIMIT 1")
    ready = len(planner.ready_tasks(db, m["id"])) if m else 0
    running = bool(db.one("SELECT id FROM tasks WHERE state='running'"))
    if not m:
        cont = "sem_backlog"                              # nada a fazer: o motor não tem missão ativa
    elif recent or running:
        cont = "progredindo"
    elif ready:
        cont = "DEFEITO_parado_com_trabalho_disponivel"   # há tarefa pronta e nenhum artefato de progresso na janela
    elif blocks:
        cont = "bloqueio_conhecido_aguardando_recurso"    # espera legítima: não repetir tentativa até o recurso voltar
    else:
        cont = "concluido_ou_ocioso"
    return {"continuidade": cont, "janela_s": window, "idade_ultimo_artefato_s": ages, "artefatos_na_janela": sorted(recent),
            "tarefas_prontas": ready, "bloqueios_conhecidos": blocks}
