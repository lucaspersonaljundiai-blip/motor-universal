"""Gerenciador de recursos: limites configuráveis de custo (por dia e total), tempo e tentativas."""
from __future__ import annotations
import re, time

DEFAULT_LIMITS = {"max_cost": 20.0, "max_cost_day": 10.0, "max_seconds": 6 * 3600, "max_attempts_per_task": 6, "max_parallel": 1}
TIME_REASON = "limite de tempo da execução atingido"      # também é a chave do pedido em approvals
DIA = "gasto de hoje chegou ao teto"
_NOVO_TETO = re.compile(r"; aprovar sobe o limite total para US\$ (\d+\.\d\d)$")


class Budget:
    def __init__(self, db, limits=None):
        self.db = db
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        self.t0 = time.time()
        self._used = self._time_approvals()     # aprovações anteriores a este processo não renovam o prazo

    def _time_approvals(self):
        """Ids dos pedidos de limite de tempo aprovados diretamente por humano (autorização lembrada não conta)."""
        rows = self.db.rows("SELECT id,state FROM approvals WHERE kind='despesa' AND descr=? ORDER BY id", (TIME_REASON,))
        return {r["id"] for r in rows if r["state"].startswith("approved:") and ":autorizacao#" not in r["state"]}

    def record(self, task_id, executor, cost, seconds):
        self.db.insert("usage", task_id=task_id, executor=executor, cost=float(cost or 0), seconds=float(seconds or 0), ts=time.time())

    def totals(self):
        r = self.db.one("SELECT COALESCE(SUM(cost),0) c, COALESCE(SUM(seconds),0) s FROM usage")
        return {"cost": r["c"], "seconds": r["s"]}

    def _teto(self):
        """Limite total: o configurado ou o maior valor que o próprio Lucas aprovou. O pedido diz o valor novo; decisão
        automática e autorização lembrada não sobem limite de dinheiro."""
        teto = float(self.limits["max_cost"])
        for r in self.db.rows("SELECT descr,state FROM approvals WHERE kind='despesa' AND state LIKE 'approved:%'"):
            m = _NOVO_TETO.search(r["descr"])
            if m and "automatico" not in r["state"] and ":autorizacao#" not in r["state"]:
                teto = max(teto, float(m[1]))
        return teto

    def hoje(self):
        """Gasto desde a meia-noite deste computador."""
        d = time.localtime(time.time())
        meia_noite = time.mktime((d.tm_year, d.tm_mon, d.tm_mday, 0, 0, 0, 0, 0, -1))
        return self.db.one("SELECT COALESCE(SUM(cost),0) c FROM usage WHERE ts>=?", (meia_noite,))["c"]

    def resumo(self):
        return {"dia": round(self.hoje(), 2), "teto_dia": float(self.limits["max_cost_day"]),
                "total": round(self.totals()["cost"], 2), "teto": self._teto()}

    def check(self):
        """Retorna None se ok, ou motivo da parada (exige autorização de Lucas para ampliar; o teto do dia volta sozinho)."""
        t, teto = self.totals(), self._teto()
        if t["cost"] >= teto:
            degrau = max(1.0, float(self.limits["max_cost_day"]))
            novo = teto + degrau * (1 + int((t["cost"] - teto) // degrau))
            return f"limite de custo atingido ({t['cost']:.2f}/{teto:.2f}); aprovar sobe o limite total para US$ {novo:.2f}"
        hoje = self.hoje()
        if hoje >= self.limits["max_cost_day"]:
            return f"{DIA} (US$ {hoje:.2f} de US$ {self.limits['max_cost_day']:.2f})"
        if time.time() - self.t0 >= self.limits["max_seconds"]:
            new = self._time_approvals() - self._used
            if not new:
                return TIME_REASON
            self._used.add(min(new))            # cada aprovação vale uma única vez
            self.t0 = time.time()               # mais um período igual ao limite, contado a partir de agora
        return None
