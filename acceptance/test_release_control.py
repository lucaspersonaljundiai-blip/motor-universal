import os, subprocess, sys, tempfile, unittest

from motor import guard, release

SLEEPER = "import time\nwhile True: time.sleep(1)\n"
BROKEN = b"\xff\xfe\x00lixo"


class ReleaseControlFilesTests(unittest.TestCase):
    def setUp(self):
        self.repo, tmp = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.g = lambda *a: subprocess.run(["git", "-C", self.repo, *a], capture_output=True, check=True)
        self.g("init", "-q"); self.g("config", "user.email", "t@t"); self.g("config", "user.name", "t")
        os.makedirs(os.path.join(self.repo, "motor"))
        self.st = os.path.join(tmp, "st"); os.makedirs(os.path.join(self.st, "releases"))
        script = os.path.join(tmp, "d.py"); open(script, "w").write(SLEEPER)
        self.guard = guard.Guard([sys.executable, script], tmp, state_dir=self.st, db_path=os.path.join(self.st, "m.db"))
        self.addCleanup(lambda: self.guard.stop_daemon("teste"))

    def make(self, value):
        open(os.path.join(self.repo, "motor", "a.py"), "w").write(f"V={value}\n")
        self.g("add", "-A"); self.g("commit", "-qm", str(value))
        return release.create(self.repo, self.st)[0]

    def put(self, name, data):
        open(os.path.join(self.st, "releases", name), "wb").write(data)

    def refuses(self):
        self.assertEqual(self.guard.run_once(), "release_invalida"); self.assertIsNone(self.guard.proc)

    def test_broken_current_without_previous_never_runs_the_working_tree(self):
        self.make(1); self.put("CURRENT", BROKEN); self.refuses()

    def test_current_pointing_to_missing_release_never_runs_the_working_tree(self):
        self.put("CURRENT", b"000000000000"); self.refuses()

    def test_broken_current_returns_to_intact_previous(self):
        first = self.make(1); self.make(2); self.put("CURRENT", BROKEN)
        self.assertEqual(self.guard.run_once(), "iniciado"); self.assertEqual(self.guard.release_id, first)

    def test_unreadable_bad_list_refuses_without_raising(self):
        self.make(1); self.put("BAD", BROKEN); self.refuses()

    def test_broken_previous_makes_rollback_unavailable_without_raising(self):
        self.make(1); self.make(2); self.put("PREVIOUS", BROKEN)
        self.assertEqual(release.rollback(self.st), (None, None))

    def test_no_release_at_all_still_runs_in_tree_mode(self):
        self.assertEqual(self.guard.run_once(), "iniciado")


if __name__ == "__main__":
    unittest.main()
