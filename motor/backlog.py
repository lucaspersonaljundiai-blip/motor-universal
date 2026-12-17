"""Lista de espera (embreagem dupla): a próxima missão fica preparada e já carregada antes de a atual acabar,
para o motor trocar de tarefa no mesmo instante. Transforma o mapa e as ocorrências abertas em missões na pasta da fila, em ordem de gravidade.
A lista é refeita sempre que o conjunto de ocorrências muda. Cada missão leva a marca 'origem' para nunca ser
carregada duas vezes, e as ocorrências que ela cobre ficam 'in_progress' enquanto há tarefa por concluir.

Uso: py -m motor.backlog [--carregar]  (com --carregar, põe a próxima missão para rodar se não há nada em andamento)
"""
import hashlib, json, os, re, sys, time

from . import issues, planner, regua

GRAVIDADE = {"critica": 0, "alta": 1, "media": 2, "baixa": 3}
REGRAS = (" Os testes em acceptance/ e tests/ sao protegidos e NAO podem ser alterados; testes novos ficam para a "
          "revisao humana. Nao enfraqueca nenhuma protecao. Preserve a quebra de linha dos arquivos. "
          "Ao terminar responda apenas: FEITO. Se, depois de conferir o codigo, voce concluir que NAO ha nada a mudar "
          "(ja resolvido ou sem defeito no codigo), nao altere nada e responda com a primeira linha "
          "'SEM MUDANCA NECESSARIA', depois o motivo em portugues e os trechos que provam, no formato "
          "motor/arquivo.py:10-40. Um auditor independente vai conferir esses trechos.")
ENGATADAS = 1     # missões carregadas além da atual: a próxima marcha já engatada
MAPA_DEPOIS = ["Motor chama a lista de espera sozinho a cada ciclo (hoje quem chama e o painel).",
               "Testes de regressao para cada conserto da lista (escritos fora do executor).",
               "Nova auditoria final completa: outra IA confere o motor inteiro; achados viram ocorrencias e a lista "
               "se refaz sozinha.",
               "Repetir conserto + auditoria ate a auditoria aprovar: etapa 13 concluida.",
               "Ligar no Time Sanguino: depende da orientacao do Lucas (sem mexer na Lara).",
               "Programa pronto: tudo funcionando sozinho, conferido e em uso."]


def _cobertas(db):
    """Ocorrências já entregues a alguma missão: {id: [estados das tarefas]}."""
    out = {}
    for t in db.rows("SELECT state, spec FROM tasks"):
        for i in json.loads(t["spec"] or "{}").get("issues", []):
            out.setdefault(int(i), []).append(t["state"])
    return out


def _achado_so_de_teste(r):
    """Achado de auditoria (registrado antes da OC225 como do motor) que só pede teste novo."""
    return ((r["fingerprint"] or "").startswith("aud-fora-")
            and issues.so_pede_teste(r["descr"].split("(auditoria): ", 1)[-1]))


def _achado_sem_defeito(db, r):
    """Achado de auditoria que não é defeito de verdade, ou que já vem de uma corrente longa de achados."""
    if not (r["fingerprint"] or "").startswith("aud-fora-"):
        return False
    pai = regua._NASCEU.search(r["descr"] or "")
    return (not regua.defeito_de_verdade(r["descr"].split("(auditoria): ", 1)[-1])
            or regua.geracao(db, pai[1] if pai else "") >= regua.MAX_GERACOES)


def _entregar_a_revisao(db):
    for r in db.rows("SELECT * FROM issues WHERE state='open' AND owner='motor' AND task_id IS NULL"):
        if _achado_so_de_teste(r):
            db.update("issues", r["id"], owner="lucas")
            issues.note(db, r["id"], "só pede teste novo: fica para a revisão humana")


def candidatas(db):
    """Ocorrências que o próprio motor pode resolver, da mais grave para a menos grave."""
    rows = db.rows("SELECT * FROM issues WHERE state IN ('open','in_progress') AND owner='motor' "
                   "AND task_id IS NULL")
    cob = _cobertas(db)
    livres = [r for r in rows if r["id"] not in cob and r["state"] == "open"
              and not _achado_so_de_teste(r)     # OC225: missão impossível; fica para a revisão humana
              and not _achado_sem_defeito(db, r)  # ordem do Lucas: só defeito de verdade, e a corrente tem limite
              and not (r["fingerprint"] or "").startswith(("quota-", "rede-"))]   # recurso externo: não há código a mudar
    return sorted(livres, key=lambda r: (-int(r["mandatory"] or 0), GRAVIDADE.get(r["severity"], 9), r["id"]))


def arquivos_citados(texto):
    """Arquivos do motor citados na ocorrência: o executor já começa sabendo onde mexer."""
    vistos = []
    for a in re.findall(r"\bmotor/[\w/]+\.py\b", texto or ""):
        if a not in vistos:
            vistos.append(a)
    return vistos


FORMATO = 4  # muda quando o jeito de montar a missao muda: a lista e refeita na hora


def criterio_do_motor(criterio):
    """O criterio da ocorrencia como o motor consegue cumprir: relatorio da auditoria e referencia externa (fora do
    projeto e fora do escopo) e teste novo e protegido (fica para a revisao humana, como teste de aceite)."""
    partes, pede_teste = [], False
    for p in re.split(r"[;\n]", criterio or ""):
        p = p.strip().rstrip(".")
        if not p or re.search(r"relat[oó]rio|auditoria-motor/", p, re.I):
            continue
        if re.search(r"\bteste", p, re.I):
            pede_teste = True
            p = re.sub(r",?\s*com teste\b:?", "", p, flags=re.I).strip(" ,:")
            if re.match(r"(corre[cç][aã]o (com )?)?(teste|que reproduz)|cada item corrigido$|corre[cç][aã]o$", p, re.I):
                continue          # so pedia o teste
        partes.append(p)
    if pede_teste:
        partes.append("o teste que reproduz o cenario e escrito por fora, como teste de aceite: se existir em "
                      "acceptance/, precisa passar; nao crie arquivos de teste")
    return "; ".join(partes) or "-"


def missao_de(r):
    key = f"OC{r['id']}"
    citados = arquivos_citados(r["descr"])
    prompt = (f"Corrigir a ocorrencia {r['id']} do motor: {r['descr']}\nCriterio de pronto: {criterio_do_motor(r['criteria'])}."
              + (f"\nComece por: {', '.join(citados)}." if citados else "") + REGRAS)
    task = {"key": key, "title": f"Ocorrencia {r['id']}: {r['descr'][:70]}", "prompt": prompt,
            "test_cmd": "py -W ignore -m unittest discover -s tests -t .", "test_timeout": 1200,
            "allowed_paths": ["motor/*"], "prio": 1, "deps": [], "reqs": [key], "issues": [r["id"]]}
    return {"title": f"Lista de espera: ocorrencia {r['id']}", "origem": f"ocorrencia-{r['id']}",
            "requirements": [{"key": key, "text": task["title"]}], "tasks": [task]}


def refazer(db, fila):
    """Regrava a pasta da fila se as ocorrências mudaram. Devolve True se refez."""
    _entregar_a_revisao(db)
    lista = candidatas(db)
    assinatura = hashlib.sha256(json.dumps([FORMATO] + [(r["id"], r["severity"], r["descr"], r["criteria"]) for r in lista]).encode()).hexdigest()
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
    for n, r in enumerate(lista, 1):
        m = missao_de(r)
        problemas = planner.validate(*planner.load_plan(json.dumps(m))[1:])  # conferida antes: entra sem tropeço
        if problemas:
            issues.note(db, r["id"], f"lista de espera: plano com problema {problemas}")
            continue
        with open(os.path.join(fila, f"{n:03d}-oc{r['id']}.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(m, fh, ensure_ascii=True, indent=1)
    with open(marca, "w", encoding="utf-8") as fh:
        fh.write(assinatura)
    escrever_lista(db, fila)
    return True


def escrever_lista(db, fila):
    """LISTA.txt: como a fila está organizada agora (refeita a cada chamada, é barato)."""
    agora = db.rows("SELECT m.id mid, t.title, t.state FROM tasks t JOIN missions m ON m.id=t.mission_id "
                    "WHERE m.state='active' AND m.id IN (SELECT mission_id FROM tasks WHERE state<>'done') ORDER BY m.id, t.prio, t.id")
    arquivos = sorted(f for f in os.listdir(fila) if f.endswith(".json"))
    linhas = [f"Lista de espera · {time.strftime('%d/%m %H:%M')} · {len(arquivos)} tarefas esperando", "",
              "EM ANDAMENTO / ENGATADAS (ja carregadas no motor)"]
    nomes = {"done": "pronta", "running": "fazendo", "ready": "na vez", "awaiting_audit": "em auditoria",
             "awaiting_push": "gravando", "blocked": "TRAVADA", "blocked_human": "ESPERA O LUCAS"}
    linhas += [f"  missao {r['mid']} · {nomes.get(r['state'], r['state'])} · {r['title']}" for r in agora] or ["  nada"]
    linhas += ["", "ESPERANDO A VEZ (da mais grave para a menos grave)"]
    for n, a in enumerate(arquivos, 1):
        m = json.load(open(os.path.join(fila, a), encoding="utf-8"))
        t = m["tasks"][0]
        linhas.append(f"{n}. {t['title']}")
    if not arquivos:
        linhas.append("  vazia")
    linhas += ["", "DEPOIS, PELO MAPA"] + [f"- {m}" for m in MAPA_DEPOIS]
    voce = db.rows("SELECT id, descr FROM issues WHERE state='open' AND owner='lucas' ORDER BY id")
    if voce:
        linhas += ["", "DEPENDE DO LUCAS"] + [f"- ocorrencia {r['id']}: {r['descr'][:110]}" for r in voce]
    with open(os.path.join(fila, "LISTA.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(linhas) + "\n")


def carregar_proxima(db, fila):
    """Embreagem dupla: mantém sempre uma missão engatada além da atual (sem pausa/emergência).
    O motor faz uma missão por vez, em ordem, então a engatada só começa quando a atual termina, sem espera."""
    if db.get_ctl("emergency") == "1" or db.get_ctl("paused") == "1":
        return None
    # OC118: missão cujas tarefas esperam só o Lucas não está engatada (não segura a próxima da lista)
    # nem a de tarefa guardada: travada e com o pedido de nova chance já recusado (só anda se alguém decidir de novo)
    abertas = db.one("SELECT COUNT(DISTINCT t.mission_id) n FROM tasks t WHERE t.state NOT IN ('done','blocked_human') "
                     "AND NOT (t.state='blocked' AND EXISTS (SELECT 1 FROM control k JOIN approvals a "
                     "ON CAST(a.id AS TEXT)=k.value WHERE k.key='bloqueio:' || CAST(t.id AS TEXT) "
                     "AND a.state LIKE 'rejected%'))")["n"]
    if abertas > ENGATADAS:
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
        os.remove(os.path.join(fila, n))      # saiu da espera: já está engatada no motor
        escrever_lista(db, fila)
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
        if not refez:
            escrever_lista(db, fila)
        mid = carregar_proxima(db, fila) if "--carregar" in argv else None
        print(json.dumps({"refez": refez, "carregou": mid}))
    finally:
        db.close()


if __name__ == "__main__":
    main()
