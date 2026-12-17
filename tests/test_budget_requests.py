import unittest
from motor.db import Db
from motor.engine import Engine


class BudgetRequestDedupe(unittest.TestCase):
    def eng(self, mission):
        db = Db(":memory:")
        if mission:
            db.insert("missions", title="m", text="m", state="active", created=0)
            db.insert("tasks", mission_id=1, key="T1", title="T1", deps="[]", spec="{}", checkpoint="{}",
                      state={"pronta": "done", "travada": "blocked"}.get(mission, "ready"))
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

    def test_mission_with_nothing_left_to_run_never_asks(self):
        # 17/12: a Fábrica, com as 19 tarefas prontas, pedia "mais tempo" ao Lucas a cada aprovação, sem ter o que fazer
        for caso in ("pronta", "travada"):
            e = self.eng(caso)
            for _ in range(5):
                self.assertEqual(e.step(), "ocioso", caso)
            self.assertEqual(self.pending(e), [], caso)
            self.assertEqual(e.db.rows("SELECT id FROM issues WHERE owner='lucas'"), [], caso)
            self.assertIsNone(e._limite, caso)             # o aviso de "parado por limite" também não aparece

    def test_idle_daemon_never_asks(self):
        e = self.eng(False)
        for _ in range(5):
            self.assertEqual(e.step(), "sem-missão")
        self.assertEqual(self.pending(e), [])
