import subprocess, unittest

from tests.helpers import Env


class HaltBeforePublishTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        e = self.e
        self.aud = e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)
        self.eng = e.engine([e.agent("w", "writer.py", "ok", audit=False), self.aud])
        e.mission([e.task("A")])

    def published(self):
        return subprocess.run(["git", "-C", self.e.remote, "for-each-ref"], capture_output=True, text=True).stdout.strip()

    def check(self, key):
        self.assertEqual(self.published(), "")
        self.assertNotEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")
        self.e.db.set_ctl(key, "0")                          # liberado pelo Lucas: conclui sem refazer o que já vale
        self.assertEqual(self.eng.step(), "concluida")

    def test_emergency_during_tests_stops_publication(self):
        orig = self.eng._run_tests
        def run(*a):
            self.e.db.set_ctl("emergency", "1")
            return orig(*a)
        self.eng._run_tests = run
        self.eng.step()
        self.eng._run_tests = orig
        self.check("emergency")

    def test_pause_during_audit_stops_publication(self):
        orig = self.aud.run
        def run(*a, **k):
            self.e.db.set_ctl("paused", "1")
            return orig(*a, **k)
        self.aud.run = run
        self.eng.step()
        self.aud.run = orig
        self.check("paused")


if __name__ == "__main__":
    unittest.main()
