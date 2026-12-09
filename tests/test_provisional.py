import json, subprocess, unittest

from motor import planner
from tests.helpers import Env, PY

APPROVE, REJECT = "VEREDITO: APROVADO", "VEREDITO: REPROVADO"
EXISTS = lambda f: f'"{PY}" -c "import os,sys;sys.exit(0 if os.path.exists(\'{f}\') else 1)"'


class Provisional(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        e = self.e
        e.mission([e.task("A", test_cmd=EXISTS("a.txt")), e.task("B", test_cmd=EXISTS("b.txt"), deps=["A"])])

    def worker(self, *files, name="ex", every=False):
        return self.e.agent(name, "filewriter.py" if every else "stepwriter.py", *files)    # stepwriter: grava só o próximo arquivo ausente

    def st(self, k):
        return self.e.db.one("SELECT state FROM tasks WHERE key=?", (k,))["state"]

    def remote_branches(self):
        return subprocess.run(["git", "-C", self.e.remote, "for-each-ref"], capture_output=True, text=True).stdout.strip()

    def run_until_idle(self, eng, n=6):
        for _ in range(n):
            if eng.step() in ("pendente-externo", "ocioso"): break

    def test_dependent_proceeds_provisionally_without_auditor_and_nothing_is_published(self):
        e = self.e; eng = e.engine([self.worker("a.txt=1", "b.txt=2")])      # único agente: nenhuma auditoria independente possível
        self.run_until_idle(eng)
        self.assertEqual((self.st("A"), self.st("B")), ("awaiting_audit", "awaiting_audit"))
        self.assertTrue(e.db.rows("SELECT * FROM evidence WHERE kind='provisorio'"))
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='provisional_run'"))
        self.assertEqual(self.remote_branches(), "")                              # nada publicado
        self.assertFalse(e.db.rows("SELECT * FROM evidence WHERE kind='commit'"))

    def test_provisional_dependent_cannot_touch_files_of_unapproved_dependency(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=original")]), 2)       # A conclui o trabalho
        self.assertEqual(self.st("A"), "awaiting_audit")
        eng = e.engine([self.worker("a.txt=ADULTERADO", "b.txt=2", every=True)])
        eng.step()
        self.assertEqual(open(f"{e.ws}/a.txt").read(), "original")             # arquivo da dependência protegido
        self.assertNotEqual(self.st("B"), "done")
        a = e.db.rows("SELECT outcome,detail FROM attempts WHERE task_id=2 ORDER BY id")[-1]
        self.assertNotEqual(a["outcome"], "ok"); self.assertIn("a.txt", a["detail"])

    def test_queue_resumes_by_itself_when_auditor_returns_and_commits_are_per_task(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")]))
        aud = e.agent("aud", "auditor.py", APPROVE, code=False)
        eng = e.engine([self.worker("a.txt=1", "b.txt=2"), aud])               # auditor disponível de novo, sem comando humano
        self.assertEqual(eng.run(), "ocioso")
        self.assertEqual((self.st("A"), self.st("B")), ("done", "done"))
        files = lambda rev: set(e.g("show", "--name-only", "--format=", rev).split())
        self.assertEqual(files("HEAD"), {"b.txt"}); self.assertEqual(files("HEAD~1"), {"a.txt"})      # A commitada antes; B depois, so os seus
        self.assertEqual(subprocess.run(["git", "-C", e.remote, "rev-parse", "motor/work"], capture_output=True, text=True).stdout.strip(), e.g("rev-parse", "HEAD"))

    def test_dependent_is_never_finalized_before_its_dependency(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")]))
        eng = e.engine([self.worker("a.txt=1", "b.txt=2"), e.agent("aud", "auditor.py", REJECT, code=False)])
        eng.step()                                                              # reprova A
        self.assertNotEqual(self.st("B"), "done")
        self.assertFalse(e.db.rows("SELECT * FROM audits WHERE task_id=2 AND verdict='aprovado'"))

    def test_audit_rejection_invalidates_provisional_dependent_for_retest(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")]))
        eng = e.engine([self.worker("a.txt=1", "b.txt=2"), e.agent("aud", "auditor.py", REJECT, code=False)])
        self.assertEqual(eng.step(), "auditoria-reprovada")
        self.assertEqual((self.st("A"), self.st("B")), ("ready", "ready"))
        self.assertTrue(e.db.rows("SELECT * FROM evidence WHERE task_id=2 AND kind='invalidado'"))
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='provisional_invalidated'"))
        self.assertEqual(e.db.get_ctl("prov:2"), "")

    def test_disabled_flag_restores_strict_waiting(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")], provisional=False))
        self.assertEqual((self.st("A"), self.st("B")), ("awaiting_audit", "ready"))

    def test_chain_invalidation_is_recursive(self):
        e = self.e
        e.mission([e.task("C", test_cmd=EXISTS("c.txt"), deps=["B"])]) if False else None
        db = e.db
        mid = db.one("SELECT id FROM missions")["id"]
        db.insert("tasks", mission_id=mid, key="C", title="c", spec=json.dumps({"test_cmd": EXISTS("c.txt")}), deps=json.dumps(["B"]),
                  reqs=json.dumps(["C"]), prio=3, state="ready", checkpoint="{}", updated=0)
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2", "c.txt=3")]), 8)
        self.assertEqual((self.st("A"), self.st("B"), self.st("C")), ("awaiting_audit",) * 3)
        eng = e.engine([self.worker("a.txt=1", "b.txt=2", "c.txt=3"), e.agent("aud", "auditor.py", REJECT, code=False)])
        eng.step()
        self.assertEqual((self.st("A"), self.st("B"), self.st("C")), ("ready",) * 3)


if __name__ == "__main__":
    unittest.main()
