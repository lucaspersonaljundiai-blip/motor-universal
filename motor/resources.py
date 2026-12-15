"""Gerenciador de recursos: limites configuráveis de custo, tempo e tentativas."""
from __future__ import annotations
import time

DEFAULT_LIMITS = {"max_cost": 20.0, "max_seconds": 6 * 3600, "max_attempts_per_task": 6, "max_parallel": 1}
TIME_REASON = "limite de tempo da execução atingido"      # também é a chave do pedido em approvals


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

    def check(self):
        """Retorna None se ok, ou motivo da parada (exige autorização de Lucas para ampliar)."""
        t = self.totals()
        if t["cost"] >= self.limits["max_cost"]:
            return f"limite de custo atingido ({t['cost']:.2f}/{self.limits['max_cost']})"
        if time.time() - self.t0 >= self.limits["max_seconds"]:
            new = self._time_approvals() - self._used
            if not new:
                return TIME_REASON
            self._used.add(min(new))            # cada aprovação vale uma única vez
            self.t0 = time.time()               # mais um período igual ao limite, contado a partir de agora
        return None
