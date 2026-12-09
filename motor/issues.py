"""Gerenciador de ERROS, PENDÊNCIAS e LACUNAS. Não existe API de exclusão: ocorrências só mudam de estado."""
from __future__ import annotations
import json, time

KINDS = ("ERRO", "PENDENCIA", "LACUNA")
SEV = {"critica": 0, "alta": 1, "media": 2, "baixa": 3}
OPEN_STATES = ("open", "in_progress", "blocked")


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
    r = db.one("SELECT history FROM issues WHERE id=?", (issue_id,))
    h = json.loads(r["history"]); h.append([time.time(), text])
    db.update("issues", issue_id, history=h, updated=time.time())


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


def open_mandatory(db):
    return db.rows("SELECT * FROM issues WHERE mandatory=1 AND state IN ('open','in_progress','blocked') ORDER BY priority,id")


def summary(db):
    out = {}
    for k in KINDS:
        out[k] = db.rows("SELECT id,descr,severity,state,owner,task_id FROM issues WHERE kind=? ORDER BY priority,id", (k,))
    return out
