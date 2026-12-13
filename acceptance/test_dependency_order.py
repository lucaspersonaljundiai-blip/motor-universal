import subprocess, time, unittest

from tests.helpers import Env, PY

EXISTS = lambda f: f'"{PY}" -c "import os,sys;sys.exit(0 if os.path.exists(\'{f}\') else 1)"'


class DependencyOrderTests(unittest.TestCase):
    def test_dependent_approved_first_waits_for_its_dependency(self):
        e = Env(); self.addCleanup(e.cleanup)
        e.mission([e.task("A", test_cmd=EXISTS("a.txt")), e.task("B", test_cmd=EXISTS("b.txt"), deps=["A"])])
        worker = lambda: e.agent("ex", "stepwriter.py", "a.txt=1", "b.txt=2")
        e.engine([worker()]).step()                                        # A pronta, sem auditor
        a = e.db.one("SELECT id FROM tasks WHERE key='A'")["id"]
        e.db.set_ctl(f"audit_after:{a}", str(time.time() + 3600))          # auditoria de A adiada
        e.engine([worker(), e.agent("aud", "auditor.py", "VEREDITO: APROVADO", code=False)]).step()
        states = {r["key"]: r["state"] for r in e.db.rows("SELECT key,state FROM tasks")}
        self.assertNotEqual(states["B"], "done")
        self.assertEqual(subprocess.run(["git", "-C", e.remote, "for-each-ref"], capture_output=True, text=True).stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
