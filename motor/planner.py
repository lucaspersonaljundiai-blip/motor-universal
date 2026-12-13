"""Planejador. Converte uma missão em requisitos e tarefas com prioridade e dependências.
Formatos aceitos: JSON estruturado (tasks com cmd de teste) ou Markdown (FASE n / listas)."""
from __future__ import annotations
import json, re, time


def parse_markdown(text):
    """Requisitos = itens numerados/listas; fases 'FASE n' viram tarefas encadeadas."""
    reqs, tasks, prev = [], [], None
    for m in re.finditer(r"^\s*FASE\s+(\d+)\s*[—\-:]\s*(.+)$", text, re.M | re.I):
        n, title = int(m.group(1)), m.group(2).strip().rstrip(".")
        key = f"F{n:02d}"
        tasks.append({"key": key, "title": title, "prio": n, "deps": [prev] if prev else [], "reqs": [key]})
        reqs.append({"key": key, "text": title, "mandatory": True})
        prev = key
    if not tasks:
        for i, m in enumerate(re.finditer(r"^\s*(?:\d+[.)]|[-*])\s+(.+)$", text, re.M), 1):
            key = f"R{i:02d}"
            reqs.append({"key": key, "text": m.group(1).strip(), "mandatory": True})
            tasks.append({"key": key, "title": m.group(1).strip()[:120], "prio": i, "deps": [], "reqs": [key]})
    return reqs, tasks


def load_plan(source: str):
    s = source.strip()
    if s.startswith("{"):
        d = json.loads(s)
        reqs = d.get("requirements") or [{"key": t["key"], "text": t["title"], "mandatory": True} for t in d["tasks"]]
        for t in d["tasks"]:
            t.setdefault("reqs", [t["key"]])
        return d.get("title", "missão"), reqs, d["tasks"]
    reqs, tasks = parse_markdown(s)
    return "missão", reqs, tasks


def validate(reqs, tasks):
    """Detecta dependência inexistente, ciclo e requisito obrigatório sem tarefa (LACUNA do plano)."""
    keys = {t["key"] for t in tasks}
    problems = []
    if not tasks:
        problems.append("missão sem tarefas (lacuna do plano)")
    if not reqs:
        problems.append("missão sem requisitos (lacuna do plano)")
    for t in tasks:
        for d in t.get("deps", []):
            if d not in keys:
                problems.append(f"{t['key']} depende de inexistente {d}")
    seen, stack = set(), set()
    graph = {t["key"]: t.get("deps", []) for t in tasks}

    def dfs(k):
        if k in stack: return True
        if k in seen or k not in graph: return False
        seen.add(k); stack.add(k)
        c = any(dfs(d) for d in graph[k]); stack.discard(k); return c
    if any(dfs(k) for k in graph):
        problems.append("ciclo de dependências")
    covered = {r for t in tasks for r in t.get("reqs", [])}
    for r in reqs:
        if r.get("mandatory", True) and r["key"] not in covered:
            problems.append(f"requisito {r['key']} sem tarefa (lacuna)")
    return problems


def create_mission(db, source: str, title=None):
    t, reqs, tasks = load_plan(source)
    problems = validate(reqs, tasks)
    mid = db.insert("missions", title=title or t, text=source, state="active", created=time.time())
    for r in reqs:
        db.insert("requirements", mission_id=mid, key=r["key"], text=r["text"], mandatory=int(r.get("mandatory", True)), status="open")
    for tk in tasks:
        db.insert("tasks", mission_id=mid, key=tk["key"], title=tk["title"], prio=tk.get("prio", 5), deps=tk.get("deps", []),
                  reqs=tk.get("reqs", []), state="ready", spec={k: v for k, v in tk.items() if k not in ("key", "title", "prio", "deps", "reqs")},
                  updated=time.time())
    return mid, problems


PROVISIONAL_OK = ("awaiting_audit", "awaiting_push")      # trabalho pronto e testado, só falta aprovação/publicação


def pending_deps(db, task):
    """Chaves das dependências que ainda NÃO estão 'done' (a tarefa só pode rodar de forma provisória sobre elas)."""
    done = {r["key"] for r in db.rows("SELECT key FROM tasks WHERE mission_id=? AND state='done'", (task["mission_id"],))}
    return [d for d in json.loads(task["deps"]) if d not in done]


def ready_tasks(db, mission_id, provisional=True):
    """Tarefas prontas: dependências 'done' — ou, com provisional=True, aguardando auditoria/publicação (continuidade
    provisória: o resultado fica retido até a dependência ser aprovada). Bloqueada não trava as independentes."""
    ok = ("done",) + (PROVISIONAL_OK if provisional else ())
    done = {r["key"] for r in db.rows(f"SELECT key FROM tasks WHERE mission_id=? AND state IN ({','.join('?' * len(ok))})", (mission_id, *ok))}
    out = []
    for t in db.rows("SELECT * FROM tasks WHERE mission_id=? AND state='ready' ORDER BY prio,id", (mission_id,)):
        if all(d in done for d in json.loads(t["deps"])):
            out.append(t)
    return out
