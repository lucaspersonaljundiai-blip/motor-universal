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

    # Ordem do Lucas (17/12): tarefa parada nunca vira pedido a ele; fica deixada de lado, anotada uma vez, e o motor segue.
    def test_blocked_task_never_asks_lucas_and_is_noted_once(self):
        for _ in range(30):
            self.e._diagnose({"id": 1})
        self.assertEqual(self.db.rows("SELECT * FROM approvals WHERE state='pending'"), [])
        # "guardada": a marca que o painel e a lista de espera já entendem (travada com decisão tomada) — uma só, nunca pendente
        guardadas = self.db.rows("SELECT t.id, a.state FROM tasks t JOIN control k ON k.key='bloqueio:'||t.id JOIN approvals a "
                                 "ON a.id=CAST(k.value AS INTEGER) WHERE t.state='blocked' AND a.state LIKE 'rejected%'")
        self.assertEqual([(g["id"], g["state"]) for g in guardadas], [(self.a, "rejected:motor")])
        self.assertEqual(len(self.db.rows("SELECT * FROM approvals")), 1)

        self.assertIn("A: o auditor reprovou o trabalho 3 vez", self.db.get_ctl("diagnostico"))
        self.assertIn("auditor reprovou", self.db.get_ctl(f"delado:{self.a}"))
        self.assertEqual(len(self.db.rows("SELECT * FROM events WHERE kind='deixada_de_lado'")), 1)
        self.assertEqual(self.db.one("SELECT state FROM tasks WHERE id=?", (self.a,))["state"], "blocked")

    def test_old_pending_request_is_closed_not_left_for_lucas(self):
        aid = self.db.insert("approvals", kind="bloqueio", descr="pedido antigo", state="pending", ts=0)
        self.db.set_ctl(f"bloqueio:{self.a}", str(aid))
        self.e._deixar_de_lado({"id": self.a, "key": "A"}, "motivo")
        self.assertEqual(self.db.one("SELECT state FROM approvals WHERE id=?", (aid,))["state"], "rejected:motor")
        self.assertEqual(len(self.db.rows("SELECT * FROM approvals")), 1)

    def test_old_approved_release_does_not_bring_the_task_back_in_a_loop(self):
        aid = self.db.insert("approvals", kind="bloqueio", descr="liberação antiga", state="approved:lucas", ts=0)
        self.db.set_ctl(f"bloqueio:{self.a}", str(aid))
        self.e._deixar_de_lado({"id": self.a, "key": "A"}, "o limite de 6 tentativas da tarefa acabou")
        nova = int(self.db.get_ctl(f"bloqueio:{self.a}"))
        self.assertNotEqual(nova, aid)
        self.assertEqual(self.db.one("SELECT state FROM approvals WHERE id=?", (nova,))["state"], "rejected:motor")
        self.assertEqual(self.db.one("SELECT state FROM approvals WHERE id=?", (aid,))["state"], "approved:lucas")   # intacto
        for _ in range(3):
            self.e._diagnose({"id": 1})
        self.assertEqual(self.db.one("SELECT state FROM tasks WHERE id=?", (self.a,))["state"], "blocked")           # sem laço
        self.assertEqual(len(self.db.rows("SELECT * FROM approvals")), 2)

    def test_idle_notice_does_not_send_lucas_to_the_panel(self):
        from motor import avisos
        self.db.insert("missions", title="m", text="", state="active", created=0)
        txt = " ".join(str(x) for x in avisos.motivo(self.e, "ocioso"))
        self.assertIn("deixada", txt); self.assertNotIn("pedidos no painel", txt)

    def test_attempt_limit_counts_the_whole_task_not_a_cycle(self):
        for _ in range(3):
            self.db.insert("attempts", task_id=self.a, executor="x", strategy=0, started=0)
        self.db.set_ctl(f"ciclo:{self.a}", "999")           # ciclo liberado não zera mais a conta
        self.assertEqual(self.e._attempts_in_cycle(self.a), 3)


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
