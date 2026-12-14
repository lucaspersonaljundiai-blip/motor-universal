"""Lista de espera: transforma o mapa e as ocorrências abertas em missões na pasta da fila, em ordem de gravidade.
A lista é refeita sempre que o conjunto de ocorrências muda. Cada missão leva a marca 'origem' para nunca ser
carregada duas vezes, e as ocorrências que ela cobre ficam 'in_progress' enquanto há tarefa por concluir.

Uso: py -m motor.backlog [--carregar]  (com --carregar, põe a próxima missão para rodar se não há nada em andamento)
"""
import hashlib, json, os, sys, time

from . import issues, planner

GRAVIDADE = {"critica": 0, "alta": 1, "media": 2, "baixa": 3}
REGRAS = (" Os testes em acceptance/ e tests/ sao protegidos e NAO podem ser alterados; testes novos ficam para a "
          "revisao humana. Nao enfraqueca nenhuma protecao. Preserve a quebra de linha dos arquivos. "
          "Ao terminar responda apenas: FEITO")
MAPA_DEPOIS = ["Auditoria final completa: outra IA confere o motor inteiro (depois que a lista acima zerar).",
               "Ligar no Time Sanguino: depende da orientacao do Lucas.",
               "Programa pronto."]


def _cobertas(db):
    """Ocorrências já entregues a alguma missão: {id: [estados das tarefas]}."""
    out = {}
    for t in db.rows("SELECT state, spec FROM tasks"):
        for i in json.loads(t["spec"] or "{}").get("issues", []):
            out.setdefault(int(i), []).append(t["state"])
    return out


def candidatas(db):
    """Ocorrências que o próprio motor pode resolver, da mais grave para a menos grave."""
    rows = db.rows("SELECT * FROM issues WHERE state IN ('open','in_progress') AND owner='motor' "
                   "AND task_id IS NULL")
    cob = _cobertas(db)
    livres = [r for r in rows if r["id"] not in cob and r["state"] == "open"]
    return sorted(livres, key=lambda r: (-int(r["mandatory"] or 0), GRAVIDADE.get(r["severity"], 9), r["id"]))


def missao_de(r):
    key = f"OC{r['id']}"
    prompt = (f"Corrigir a ocorrencia {r['id']} do motor: {r['descr']}\nCriterio de pronto: {r['criteria'] or '-'}."
              + REGRAS)
    task = {"key": key, "title": f"Ocorrencia {r['id']}: {r['descr'][:70]}", "prompt": prompt,
            "test_cmd": "py -W ignore -m unittest discover -s tests -t .", "test_timeout": 1200,
            "allowed_paths": ["motor/*"], "prio": 1, "deps": [], "reqs": [key], "issues": [r["id"]]}
    return {"title": f"Lista de espera: ocorrencia {r['id']}", "origem": f"ocorrencia-{r['id']}",
            "requirements": [{"key": key, "text": task["title"]}], "tasks": [task]}


def refazer(db, fila):
    """Regrava a pasta da fila se as ocorrências mudaram. Devolve True se refez."""
    lista = candidatas(db)
    assinatura = hashlib.sha256(json.dumps([(r["id"], r["severity"], r["descr"]) for r in lista]).encode()).hexdigest()
    os.makedirs(fila, exist_ok=True)
    marca = os.path.join(fila, ".assinatura")
    try:
        if open(marca, encoding="utf-8").read() == assinatura:
            return False
    except OSError:
        pass
    for n in os.listdir(fila):
        if n.endswith(".json"):
            os.remove(os.path.join(fila, n))
    linhas = [f"Lista de espera refeita em {time.strftime('%d/%m %H:%M')} ({len(lista)} tarefas)"]
    for n, r in enumerate(lista, 1):
        with open(os.path.join(fila, f"{n:03d}-oc{r['id']}.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(missao_de(r), fh, ensure_ascii=True, indent=1)
        linhas.append(f"{n}. [{r['severity']}] ocorrencia {r['id']}: {r['descr'][:110]}")
    linhas += ["", "Depois, pelo mapa:"] + [f"- {m}" for m in MAPA_DEPOIS]
    with open(os.path.join(fila, "LISTA.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(linhas) + "\n")
    with open(marca, "w", encoding="utf-8") as fh:
        fh.write(assinatura)
    return True


def carregar_proxima(db, fila):
    """Se nada está em andamento (e sem pausa/emergência), vira missão o primeiro arquivo da fila ainda não usado."""
    if db.get_ctl("emergency") == "1" or db.get_ctl("paused") == "1":
        return None
    if db.one("SELECT id FROM tasks WHERE state<>'done'"):
        return None
    for n in sorted(f for f in os.listdir(fila) if f.endswith(".json")):
        src = open(os.path.join(fila, n), encoding="utf-8").read()
        origem = json.loads(src).get("origem", n)
        if db.one("SELECT id FROM missions WHERE text LIKE ?", (f'%"origem": "{origem}"%',)):
            continue
        mid, problemas = planner.create_mission(db, src)
        for i in sum((t.get("issues", []) for t in json.loads(src)["tasks"]), []):
            issues.set_state(db, i, "in_progress", f"na missao {mid} da lista de espera")
        db.event("backlog_loaded", None, mission=mid, arquivo=n, problemas=problemas)
        return mid
    return None


def fechar_resolvidas(db):
    """Tarefa da lista aprovada e gravada: a ocorrência é resolvida com a evidência do commit."""
    for t in db.rows("SELECT id, spec FROM tasks WHERE state='done'"):
        for i in json.loads(t["spec"] or "{}").get("issues", []):
            r = db.one("SELECT state FROM issues WHERE id=?", (i,))
            com = db.one("SELECT id FROM evidence WHERE task_id=? AND kind='commit' ORDER BY id DESC LIMIT 1", (t["id"],))
            if r and r["state"] != "resolved" and com:
                issues.resolve(db, i, com["id"])


def main(argv=None):
    from .db import Db
    argv = sys.argv[1:] if argv is None else argv
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    db = Db(os.environ.get("MOTOR_DB", os.path.join(raiz, "state", "motor.db")))
    fila = os.path.join(raiz, "state", "espera")
    try:
        fechar_resolvidas(db)
        refez = refazer(db, fila)
        mid = carregar_proxima(db, fila) if "--carregar" in argv else None
        print(json.dumps({"refez": refez, "carregou": mid}))
    finally:
        db.close()


if __name__ == "__main__":
    main()
