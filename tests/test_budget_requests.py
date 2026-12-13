import unittest
from motor.db import Db
from motor.engine import Engine


class BudgetRequestDedupe(unittest.TestCase):
    def eng(self, mission):
        db = Db(":memory:")
        if mission:
            db.insert("missions", title="m", text="m", state="active", created=0)
        e = Engine.__new__(Engine)
        e.db, e.heartbeat_path, e.manifest, e.cfg = db, None, None, {}
        e.budget = type("B", (), {"check": lambda self: "limite de tempo da execução atingido"})()
        return e

    def pending(self, e):
        return e.db.rows("SELECT id FROM approvals WHERE state='pending' AND kind='despesa'")

    def test_limit_asks_only_once_across_many_cycles(self):
        e = self.eng(True)
        for _ in range(50):
            self.assertEqual(e.step(), "limite")
        self.assertEqual(len(self.pending(e)), 1)

    def test_idle_daemon_never_asks(self):
        e = self.eng(False)
        for _ in range(5):
            self.assertEqual(e.step(), "sem-missão")
        self.assertEqual(self.pending(e), [])
