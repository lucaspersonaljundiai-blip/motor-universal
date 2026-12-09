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
    return {"estado": state, "janela_s": window, **w, "ultimo_commit_ha_s": commit_age, "processos": procs,
            "pedidos_humanos_pendentes": sorted({p["kind"] for p in pending})}
