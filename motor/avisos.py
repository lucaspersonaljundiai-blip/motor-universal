"""O motor nunca para calado: motivo da parada e como voltar, 80% dos limites, erro exato do auditor e volta de desligamento.
Cada aviso vai para o diário (state/diario.jsonl) e para a tabela control, de onde o painel lê."""
from __future__ import annotations
import json, os, time

from . import sandbox
from .resources import DIA, TIME_REASON

ESPERA = 60             # parada mais curta que isto (troca de etapa) só aparece no painel, não no diário
DE_FORA = ("pendente-externo", "auditoria-pendente", "auditoria-inconclusiva")


def seguro(f, eng, *a):
    """Aviso com defeito nunca para o motor; fica registrado."""
    try:
        return f(eng, *a)
    except Exception as e:
        eng.db.event("aviso_falhou", None, aviso=f.__name__, erro=f"{type(e).__name__}: {e}"[:200])
        return None


def _ler(db, chave):
    try:
        v = json.loads(db.get_ctl(chave) or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def _gravar(db, chave, valor):
    novo = json.dumps(valor, ensure_ascii=False) if valor else ""
    if novo != (db.get_ctl(chave) or ""):
        db.set_ctl(chave, novo)


def diario(eng, texto, tipo="falta"):
    estado = eng.cfg.get("diario")
    if estado:
        from . import publica
        publica.anotar(estado, texto, tipo)


def _hora(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def _espera(eng, nome):
    """(até quando o agente está em espera, último erro dele)."""
    ate = float(eng.db.get_ctl(f"unavail:{nome}") or 0)
    r = eng.db.one("SELECT data FROM events WHERE kind='executor_unavailable' AND data LIKE ? ORDER BY id DESC LIMIT 1",
                   (f'%"name": "{nome}"%',))
    try:
        por = json.loads(r["data"]).get("why", "") if r else ""
    except ValueError:
        por = ""
    return ate, " ".join(por.split())[:200]


def _proxima(eng):
    """Próxima chamada ao auditor: a espera dele, ou a da tarefa que volta primeiro."""
    esp = [_espera(eng, a.name)[0] for a in eng.registry.values() if a.can("audit")]
    tarefas = [float(eng.db.get_ctl(f"audit_after:{t['id']}") or 0) for t in eng.db.rows("SELECT id FROM tasks WHERE state='awaiting_audit'")]
    return max([time.time(), *esp, min(tarefas, default=0)])


def motivo(eng, r):
    """(chave, motivo, como voltar) ou None se o motor não está parado."""
    db = eng.db
    if r == "pausado":
        return r, "o motor está em pausa", "apertar Retomar no painel"
    if r == "emergência":
        return r, "a parada de emergência está ligada", "o Lucas precisa liberar a emergência"
    if r == "limite":
        m = getattr(eng, "_limite", None) or "limite atingido"
        if m.startswith(DIA):
            return DIA, m, "nada a fazer, volta sozinho à meia-noite"
        if m == TIME_REASON:
            return m, m, "aprovar mais tempo no painel"
        return "custo", m.split(";")[0], "aprovar o pedido de gasto no painel"
    if r in ("sem-missão", "ocioso"):
        n = db.one("SELECT COUNT(*) n FROM tasks t JOIN missions m ON m.id=t.mission_id WHERE m.state='active' AND t.state='blocked'")["n"]
        if n:
            return r, f"a fila acabou; {n} tarefa(s) ficaram deixada(s) de lado e anotada(s)", "nada a fazer; pôr uma tarefa nova na fila, se quiser"
        return r, "a fila está vazia", "pôr uma tarefa nova na fila"
    if r == "aguardando-humano":
        return r, "o que sobrou na fila depende de você", "responder aos pedidos no painel"
    if r in ("executor-indisponivel", "sem-executor"):
        esp = [(a.name, *_espera(eng, a.name)) for a in eng.registry.values() if a.can("code")]
        esp = [x for x in esp if x[1] > time.time()]
        if not esp:
            return r, "nenhum programa que escreve código está disponível", "conferir a instalação e o login da Claude e da Codex"
        return (r, "quem escreve o código está fora do ar (" + "; ".join(f"{n}: {e or 'sem resposta'}" for n, _, e in esp) + ")",
                f"nada a fazer, tento de novo às {_hora(min(x[1] for x in esp))}")
    if r in DE_FORA:
        erro, sem = _ler(db, "auditor_erro"), [a.name for a in eng.registry.values() if a.can("audit") and not a.available()]
        if sem:
            return r, f"o auditor está sem chave de acesso ({', '.join(sem)})", "cadastrar a chave do auditor"
        por = f"o auditor falhou ({erro['erro']})" if erro else "o auditor ainda não conseguiu decidir"
        return r, por, f"nada a fazer, tento de novo às {_hora(_proxima(eng))}"
    if r in ("publicacao-pendente", "commit-falhou"):
        return r, "não consegui enviar o trabalho ao GitHub", "nada a fazer, tento de novo sozinho"
    return None


def parada(eng, r):
    """Depois de cada passo: registra por que parou (ou que voltou)."""
    m = motivo(eng, r)
    if not m:
        if r not in ("aguardando", "troca-pendente"):
            andando(eng, True)
        return
    chave, por, voltar = m
    ant = _ler(eng.db, "parado")
    ant.pop("tentando", None)       # a nova tentativa terminou parada de novo: não houve volta (ocorrência 296)
    if ant.get("chave") != chave:
        if chave in DE_FORA and ant.get("chave") in DE_FORA and ant.get("por") == por:
            ant["chave"] = chave    # mesma espera pelo auditor, vista por outro caminho do passo: segue a mesma parada
        else:
            ant = {"chave": chave, "desde": time.time(), "anotado": False}
    agora = {**ant, "por": por, "voltar": voltar}
    na_hora = chave in ("pausado", "emergência", "custo", DIA, TIME_REASON)
    if not ant["anotado"] and (na_hora or time.time() - ant["desde"] >= ESPERA):
        diario(eng, f"Parado por: {por}. Para voltar: {voltar}.")
        agora["anotado"] = True
    _gravar(eng.db, "parado", agora)


def andando(eng, certo=False):
    """Saiu da parada. Parado à espera do auditor, o início de uma nova tentativa ainda não é volta (ocorrência 296):
    só vale quando o passo termina sem a mesma parada (certo=True, vindo de parada)."""
    ant = _ler(eng.db, "parado")
    if ant:
        if not certo and ant.get("chave") in DE_FORA:
            if not ant.get("tentando"):
                _gravar(eng.db, "parado", {**ant, "tentando": True})
            return
        _gravar(eng.db, "parado", None)
        if ant.get("anotado"):
            diario(eng, "Voltou a trabalhar.", "feito")


def auditor(eng, nome, erro):
    """Erro exato do auditor (na hora, uma vez por erro); '' = respondeu."""
    ant = _ler(eng.db, "auditor_erro")
    if not erro:
        if ant:
            _gravar(eng.db, "auditor_erro", None)
            diario(eng, f"O auditor ({nome}) voltou a responder.", "feito")
        return
    erro = " ".join(erro.split())[:300]
    if ant.get("erro") != erro:
        diario(eng, f"O auditor ({nome}) falhou: {erro}. Continuo tentando sozinho, com espera.")
        _gravar(eng.db, "auditor_erro", {"nome": nome, "erro": erro, "desde": time.time()})


def gasto(eng):
    """Situação do gasto para o painel e aviso ao passar de 80% (uma vez por dia e uma vez por limite total)."""
    if not hasattr(eng.budget, "resumo"):
        return
    g = eng.budget.resumo()
    _gravar(eng.db, "gasto", g)
    for chave, marca, usado, teto, nome in (("aviso80:dia", time.strftime("%Y-%m-%d"), g["dia"], g["teto_dia"], "do dia"),
                                            ("aviso80:total", f"{g['teto']:.2f}", g["total"], g["teto"], "total")):
        if teto > 0 and usado >= 0.8 * teto and eng.db.get_ctl(chave) != marca:
            eng.db.set_ctl(chave, marca)
            diario(eng, f"O gasto {nome} passou de 80%: US$ {usado:.2f} de US$ {teto:.2f}.")


def volta(eng):
    """No primeiro passo do motor: se o computador desligou desde o último sinal de vida, avisa e devolve a hora em que ele ligou."""
    ligou = sandbox.ligou_em()
    try:
        batida = os.path.getmtime(eng.heartbeat_path) if eng.heartbeat_path else None
    except OSError:
        batida = None
    if not ligou or not batida or batida >= ligou - 5:
        return None
    caiu, voltou = _hora(batida), _hora(time.time())
    _gravar(eng.db, "voltou", {"caiu": caiu, "voltou": voltou, "ts": time.time()})
    eng.db.event("voltou_desligamento", None, caiu=caiu, voltou=voltou)
    diario(eng, f"Voltou após desligamento às {caiu}. De volta às {voltou}.", "feito")
    return ligou
