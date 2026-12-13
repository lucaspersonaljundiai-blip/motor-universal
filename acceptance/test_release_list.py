import os, subprocess, tempfile, unittest
from motor import release


class ReleaseListTests(unittest.TestCase):
    def setUp(self):
        self.repo, self.st = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.g = lambda *a: subprocess.run(["git", "-C", self.repo, *a], capture_output=True, check=True)
        self.g("init", "-q"); self.g("config", "user.email", "t@t"); self.g("config", "user.name", "t")
        os.makedirs(os.path.join(self.repo, "motor")); self.f = os.path.join(self.repo, "motor", "a.py")
        open(self.f, "w").write("V=1\n"); self.g("add", "-A"); self.g("commit", "-qm", "c1")

    def second(self):
        open(self.f, "w").write("V=2\n"); self.g("commit", "-qam", "c2")
        return release.create(self.repo, self.st)

    def index(self):
        return {r["sha"]: r for r in release.list_releases(self.st)}

    def test_empty_state_lists_nothing(self):
        self.assertEqual(release.list_releases(self.st), [])

    def test_current_previous_and_ok_flags(self):
        s1, _ = release.create(self.repo, self.st); s2, _ = self.second()
        L = self.index()
        self.assertEqual(set(L), {s1, s2})
        self.assertTrue(L[s2]["current"]); self.assertFalse(L[s1]["current"])
        self.assertTrue(L[s1]["previous"]); self.assertFalse(L[s2]["previous"])
        self.assertTrue(L[s1]["ok"] and L[s2]["ok"]); self.assertFalse(L[s1]["bad"] or L[s2]["bad"])

    def test_tampered_release_is_not_ok_and_rollback_marks_it_bad(self):
        s1, _ = release.create(self.repo, self.st); s2, p2 = self.second()
        open(os.path.join(p2, "motor", "a.py"), "w").write("evil")
        self.assertFalse(self.index()[s2]["ok"])
        release.rollback(self.st)
        L = self.index()
        self.assertTrue(L[s2]["bad"]); self.assertTrue(L[s1]["current"])

    def test_only_real_releases_are_listed(self):
        release.create(self.repo, self.st)
        for r in release.list_releases(self.st):
            self.assertEqual(len(r["sha"]), 12)
            self.assertEqual(sorted(r), ["bad", "current", "ok", "previous", "sha"])


if __name__ == "__main__":
    unittest.main()
