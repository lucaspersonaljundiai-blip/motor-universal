import time, unittest

from tests.helpers import Env

APPROVE = "VEREDITO: APROVADO"


class QuotaAndStarvation(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)

    def st(self, k="T1"):
        return self.e.db.one("SELECT state FROM tasks WHERE key=?", (k,))["state"]

    def test_quota_executor_marked_unavailable_and_work_switches_without_spending_attempt(self):
        e = self.e; e.mission([e.task(executor="semcota")])
        eng = e.engine([e.agent("semcota", "quota.py", audit=False), e.agent("outro", "writer.py", "ok", audit=False),
                        e.agent("aud", "auditor.py", APPROVE, code=False)])
        self.assertEqual(eng.step(), "executor-indisponivel")
        self.assertEqual(e.db.one("SELECT COUNT(*) n FROM attempts")["n"], 0)          # cota não é tentativa
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='executor_unavailable'"))
        eng.run(max_steps=5); self.assertEqual(self.st(), "done")
        self.assertEqual(e.db.one("SELECT executor FROM attempts")["executor"], "outro")
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE fingerprint='quota-semcota' AND state!='resolved'"))   # registrado, não escondido

    def test_only_executor_without_quota_waits_and_returns_by_itself_no_human_request(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("unico", "quota.py", audit=False), e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng.step(); self.assertEqual(eng.step(), "executor-indisponivel")
        self.assertFalse(e.db.rows("SELECT * FROM approvals"))
        self.assertEqual(self.st(), "ready")
        e.db.set_ctl("unavail:unico", str(time.time() - 1))                             # espera expirou: volta a tentar sozinho
        eng.registry["unico"] = e.agent("unico", "writer.py", "ok", audit=False)
        eng.run(max_steps=5); self.assertEqual(self.st(), "done")

    def test_quota_auditor_is_marked_unavailable_and_approval_stays_pending(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ex", "writer.py", "ok", audit=False), e.agent("audq", "quota.py", code=False)])
        eng.step()
        self.assertNotEqual(self.st(), "done")
        self.assertTrue(e.db.get_ctl("unavail:audq"))
        eng.step(); self.assertEqual(self.st(), "awaiting_audit")                         # nenhuma aprovação simulada

    def test_task_waiting_for_audit_does_not_starve_independent_tasks(self):
        e = self.e; e.mission([e.task("A"), e.task("B")])
        eng = e.engine([e.agent("solo", "writer.py", "ok")])                             # sem auditor independente
        r = eng.run(max_steps=8)
        self.assertEqual((self.st("A"), self.st("B")), ("awaiting_audit", "awaiting_audit"))   # B rodou mesmo com A pendente
        self.assertEqual(r, "pendente-externo")


if __name__ == "__main__":
    unittest.main()
