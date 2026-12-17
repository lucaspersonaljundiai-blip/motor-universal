"""Gerenciador de ERROS, PENDÊNCIAS e LACUNAS. Não existe API de exclusão: ocorrências só mudam de estado."""
from __future__ import annotations
import hashlib, json, re, time

from .db import transaction      # camada de baixo: issues não depende de watchdog (que depende de issues)

KINDS = ("ERRO", "PENDENCIA", "LACUNA")
SEV = {"critica": 0, "alta": 1, "media": 2, "baixa": 3}
OPEN_STATES = ("open", "in_progress", "blocked")

# OC225: achado que só pede teste novo. O motor não pode criar testes (são protegidos): é revisão humana.
_PEDE_TESTE = re.compile(
    r"^(?:(?:ainda|tamb[eé]m)\s+)?(?:"
    r"(?:falta(?:m|ndo)?|faltou|n[aã]o\s+(?:h[aá]|existem?)|aus[eê]ncia\s+de|adicionar|criar|escrever|incluir|acrescentar)\s+"
    r"(?:(?:um|uma|o|os|nenhum|novos?|algum)\s+)?(?:casos?\s+de\s+)?testes?\b"
    r"|(?:nenhum\s+teste|sem\s+testes?\s+(?:de|para|que))\b"
    r"|cobertura\s+de\s+testes?\s+(?:ausente|insuficiente|faltando)"
    r"|(?:os?\s+testes?|a\s+su[ií]te)\b[^,]*?\bn[aã]o\s+(?:cobrem?|exercitam?|verificam?|testam?)\b)"
    r"|\bn[aã]o\s+(?:tem|t[eê]m|possui|possuem)\s+(?:nenhum\s+)?testes?\b"
    r"|\bn[aã]o\s+(?:[eé]|est[aá]|s[aã]o|est[aã]o|foi)\s+"
    r"(?:testad[oa]s?\b|cobert[oa]s?\s+(?:por\s+(?:nenhum\s+)?|pelos?\s+)testes?\b)"
    r"|\bsem\s+(?:cobertura\s+de\s+)?testes?\s*$", re.I)
# sinal de que, além do teste, há algo a dizer sobre o código
_TAMBEM_DEFEITO = re.compile(
    r"\b(?:mas|por[eé]m|contudo|entretanto|porque|pois|al[eé]m\s+d\w+|o\s+que|bugs?|defeitos?)\b|,\s*e\s|"
    r"\be\s+(?:o|a)\s+(?:c[oó]digo|motor|fun[cç][aã]o|m[eé]todo|executor|auditor|painel)\b", re.I)
# OC230: a redação é livre e a regex não a esgota; quem escreve o achado (o auditor) declara o tipo com esta marca.
MARCA_SO_TESTE = "[SÓ TESTE]"
_MARCADO = re.compile(r"^[\W_]*\[\s*s[oóÓ]\s+teste\s*\]", re.I)


def so_pede_teste(achado):
    """True se TODAS as frases pedem teste (a marca do auditor vale como pedido só para a primeira) e não há sinal
    de defeito no código. Na dúvida é False: segue como defeito de código."""
    marcado = _MARCADO.match(achado or "")
    texto = re.sub(r"`[^`\n]*`", " X ", (achado or "")[marcado.end() if marcado else 0:])
    texto = re.sub(r"\S*(?:[/\\_]|\w[.:]\w)[^\s:;,.]*", " X ", texto)
    frases = [f.strip(" -*()[]\"'") for f in re.split(r"[.;:!?\n]+", texto)]
    frases = [f for f in frases if re.sub(r"\bX\b|[\W\d_]", "", f)]
    return bool(frases) and all(((marcado and i == 0) or _PEDE_TESTE.search(f)) and not _TAMBEM_DEFEITO.search(f)
                                for i, f in enumerate(frases))


def open_issue(db, kind, descr, severity="media", task_id=None, owner=None, criteria="",
               deps=None, fingerprint=None, mandatory=True):
    assert kind in KINDS and severity in SEV
    if fingerprint:  # deduplicação: mesma causa não vira nova ocorrência, só novo histórico
        ex = db.one("SELECT * FROM issues WHERE fingerprint=? AND state IN ('open','in_progress','blocked')", (fingerprint,))
        if ex:
            note(db, ex["id"], "recorrência observada")
            return ex["id"]
    now = time.time()
    return db.insert("issues", kind=kind, task_id=task_id, descr=descr, severity=severity,
                     priority=SEV[severity], deps=deps or [], owner=owner, state="open",
                     criteria=criteria or "Causa raiz corrigida, teste de regressão aprovado, evidência registrada.",
                     fingerprint=fingerprint, history=[[now, "criada"]], mandatory=int(mandatory),
                     created=now, updated=now)


def note(db, issue_id, text):
    """Acrescenta ao histórico num único UPDATE atômico (sem ler-modificar-gravar no cliente):
    processos concorrentes nunca sobrescrevem anotações uns dos outros."""
    now = time.time()
    if db.pg:
        q = ("UPDATE issues SET history=(COALESCE(history,'[]')::jsonb || "
             "jsonb_build_array(jsonb_build_array(?::double precision, ?::text)))::text, updated=? WHERE id=?")
    else:
        q = "UPDATE issues SET history=json_insert(COALESCE(history,'[]'),'$[#]',json_array(?,?)), updated=? WHERE id=?"
    if not db.cas(q, (now, str(text), now, issue_id)):
        raise ValueError(f"ocorrência {issue_id} inexistente")


def set_state(db, issue_id, state, text=""):
    assert state in ("open", "in_progress", "blocked", "resolved")
    note(db, issue_id, f"{state}: {text}")
    db.update("issues", issue_id, state=state)


def resolve(db, issue_id, evidence_id):
    """Resolver exige evidência existente. Sem evidência, recusa."""
    if not evidence_id or not db.one("SELECT id FROM evidence WHERE id=?", (evidence_id,)):
        raise ValueError("resolução exige evidência registrada")
    db.update("issues", issue_id, resolution=f"evidence:{evidence_id}")
    set_state(db, issue_id, "resolved", f"evidência {evidence_id}")


NUMERO_PEDIDO = "{numero_do_pedido}"      # marcador na descrição: vira o id do próprio pedido


def request_human(db, kind, descr, why, task_id=None):
    """Autorização humana indispensável: registra pedido (com justificativa objetiva) + pendência dona 'lucas'.
    Deduplica pedidos pendentes idênticos. O motor segue com as tarefas independentes; não bloqueia o laço."""
    ex = db.one("SELECT id FROM approvals WHERE state='pending' AND kind=? AND descr=REPLACE(?,?,CAST(id AS TEXT))",
                (kind, descr, NUMERO_PEDIDO))
    if ex:
        return ex["id"]
    from . import authz      # autorização já concedida e ainda válida: não pergunta de novo
    cover = authz.find(db, kind, descr)
    if cover:
        authz.consume(db, cover)
        with transaction(db):     # o id só existe após o INSERT: o marcador nunca fica gravado
            aid = db.insert("approvals", kind=kind, descr=descr, state=f"approved:{cover['granted_by']}:autorizacao#{cover['id']}", ts=time.time())
            db.exec("UPDATE approvals SET descr=? WHERE id=?", (descr.replace(NUMERO_PEDIDO, str(aid)), aid))
        return aid
    with transaction(db):
        aid = db.insert("approvals", kind=kind, descr=f"{descr} | justificativa: {why}", state="pending", ts=time.time())
        descr = descr.replace(NUMERO_PEDIDO, str(aid))
        db.exec("UPDATE approvals SET descr=? WHERE id=?", (descr, aid))   # grava sem justificativa e com o id no marcador (base da dedupe)
    open_issue(db, "PENDENCIA", f"Aguardando autorização humana ({kind}): {descr}. Justificativa: {why}", "alta", task_id,
               owner="lucas", fingerprint=f"human-{kind}-{descr}"[:200],
               criteria="Aprovação humana registrada em approvals (aprovada por Lucas).")
    return aid


def _MARK_OK(descr):
    return " | escopo=" in descr


def approve(db, approval_id, by="lucas"):
    """Somente ação humana (CLI/painel autenticado) chama isto; o motor nunca aprova pedidos próprios."""
    # Só concede/fecha se ESTA chamada mudou o pedido de pendente para aprovado (CAS atômico).
    # Pedido rejeitado, inexistente ou já decidido não concede nada.
    if not db.cas("UPDATE approvals SET state=? WHERE id=? AND state='pending'", (f"approved:{by}", approval_id)):
        return
    ap = db.one("SELECT kind,descr,state FROM approvals WHERE id=?", (approval_id,))
    if not ap:
        return
    close_human_issue(db, approval_id)
    from . import authz      # aprovação humana vira autorização lembrada (escopo exato, auditada em events)
    if ap and ap["kind"] == authz.BUNDLE_KIND and _MARK_OK(ap["descr"]):
        authz.grant_from_approval(db, ap["descr"], by, f"pedido#{approval_id}")
    elif ap and (ap["kind"] in ("permissao", "autenticacao", "credencial") or ap["kind"] in authz.DEV_KINDS):
        if not authz.find(db, ap["kind"], ap["descr"]):
            ttl = authz.DEV_TTL if ap["kind"] in authz.DEV_KINDS else None
            authz.grant(db, ap["kind"], authz.exact(ap["descr"]), by=by, source=f"pedido#{approval_id}", ttl=ttl)


def close_human_issue(db, approval_id):
    """Fecha a pendência 'aguardando autorização' do pedido já APROVADO, com a própria aprovação como evidência."""
    ap = db.one("SELECT kind,descr,state FROM approvals WHERE id=?", (approval_id,))
    if not ap or not ap["state"].startswith("approved:"):
        return []
    open_ = db.rows("SELECT id FROM issues WHERE fingerprint=? AND state IN ('open','in_progress','blocked')",
                    (f"human-{ap['kind']}-{ap['descr']}"[:200],))
    if not open_:
        return []
    ev = add_evidence(db, "aprovacao_humana", f"pedido#{approval_id} {ap['state']}: {ap['kind']}: {ap['descr']}")
    for i in open_:
        resolve(db, i["id"], ev)
    return [i["id"] for i in open_]


def add_evidence(db, kind, content, task_id=None):
    content = content[-20000:]
    return db.insert("evidence", task_id=task_id, kind=kind, content=content,
                     sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(), ts=time.time())


def open_mandatory(db):
    return db.rows("SELECT * FROM issues WHERE mandatory=1 AND state IN ('open','in_progress','blocked') ORDER BY priority,id")


def summary(db):
    out = {}
    for k in KINDS:
        out[k] = db.rows("SELECT id,descr,severity,state,owner,task_id FROM issues WHERE kind=? ORDER BY priority,id", (k,))
    return out
