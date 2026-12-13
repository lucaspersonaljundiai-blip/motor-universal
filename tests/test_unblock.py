import json, unittest
from motor import issues
from motor.db import Db
from motor.engine import Engine


def engine(db):
    e = Engine.__new__(Engine)
    e.db, e.cfg = db, {}
    e.pick_auditor = lambda t: None
    return e


def task(db, key, state, deps=()):
    return db.insert("tasks", mission_id=1, key=key, title=key, state=state, deps=json.dumps(list(deps)), spec="{}", checkpoint="{}")


class Diagnose(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:"); self.e = engine(self.db)
        self.a = task(self.db, "A", "blocked"); task(self.db, "B", "ready", ["A"])
        for _ in range(3):
            self.db.insert("audits", task_id=self.a, auditor="x", verdict="reprovado", notes="n", ts=0)

    def pending(self):
        return self.db.rows("SELECT * FROM approvals WHERE kind='bloqueio' AND state='pending'")

    def test_one_plain_pending_across_many_cycles(self):
        for _ in range(30):
            self.e._diagnose({"id": 1})
        p = self.pending()
        self.assertEqual(len(p), 1)
        self.assertIn("auditor reprovou o trabalho 3 vez", p[0]["descr"]); self.assertIn("B", p[0]["descr"])
        self.assertIn("A: o auditor", self.db.get_ctl("diagnostico"))

    def test_never_unblocks_without_human_and_rejection_stays_blocked(self):
        self.e._diagnose({"id": 1})
        self.db.exec("UPDATE approvals SET state='rejected:lucas'")
        for _ in range(5):
            self.e._diagnose({"id": 1})
        self.assertEqual(self.db.one("SELECT state FROM tasks WHERE id=?", (self.a,))["state"], "blocked")
        self.assertEqual(self.pending(), [])

    def test_human_approval_opens_exactly_one_new_cycle(self):
        self.db.insert("attempts", task_id=self.a, executor="x", strategy=0, started=0)
        self.e._diagnose({"id": 1})
        issues.approve(self.db, self.pending()[0]["id"], by="lucas-painel")
        self.e._diagnose({"id": 1})
        self.assertEqual(self.db.one("SELECT state FROM tasks WHERE id=?", (self.a,))["state"], "ready")
        self.assertEqual(self.e._attempts_in_cycle(self.a), 0)
        self.db.update("tasks", self.a, state="blocked")
        self.e._diagnose({"id": 1})
        self.assertEqual(len(self.pending()), 1)          # novo bloqueio pede de novo: aprovação não é permanente


class PostgresColumns(unittest.TestCase):
    def test_every_create_table_uses_double_precision(self):
        db = Db.__new__(Db); db.pg = True
        out = db._sql("CREATE TABLE IF NOT EXISTS authorizations(ts REAL, expires REAL, surreal TEXT)")
        self.assertNotIn(" REAL", out); self.assertEqual(out.count("DOUBLE PRECISION"), 2); self.assertIn("surreal", out)

    def test_existing_real_columns_are_widened_only_in_our_tables(self):
        db = Db.__new__(Db); done = []
        db.rows = lambda q, p=(): [{"table_name": "authorizations", "column_name": "ts"}, {"table_name": "alheia", "column_name": "x"}]
        db.exec = lambda q, p=(): done.append(q)
        db._widen_real_columns()
        self.assertEqual(done, ["ALTER TABLE authorizations ALTER COLUMN ts TYPE DOUBLE PRECISION"])
