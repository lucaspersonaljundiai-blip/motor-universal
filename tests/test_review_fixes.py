import os, sys, tempfile, time, unittest

from motor import sandbox, security, vcs
from motor.db import Db
from tests.helpers import Env, PY

FRESH = ("import os,sys,time\ntime.sleep(3)\nfresh = os.path.exists(sys.argv[1]) and time.time()-os.path.getmtime(sys.argv[1]) < 1.5\n")


class HeartbeatDuringLongStepsTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        self.hb = os.path.join(self.e.tmp, "hb")

    def script(self, name, body):
        p = os.path.join(self.e.scripts, name); open(p, "w").write(FRESH + body); return p

    def run_one(self, auditor, test_cmd):
        e = self.e
        eng = e.engine([e.agent("w", "writer.py", "ok", audit=False), auditor], heartbeat=self.hb, check_interval=0.2)
        e.mission([e.task(test_cmd=test_cmd)])
        return eng.step()

    def test_tests_and_audit_keep_the_heartbeat_fresh(self):
        check = self.script("check_hb.py", "sys.exit(0 if fresh else 1)\n")
        self.script("audit_hb.py", "sys.stdin.read()\nprint('VEREDITO: APROVADO' if fresh else 'VEREDITO: REPROVADO')\n")
        aud = self.e.agent("a", "audit_hb.py", self.hb, code=False)
        self.assertEqual(self.run_one(aud, f'"{PY}" "{check}" "{self.hb}"'), "concluida")


class InconclusiveAuditTests(unittest.TestCase):
    def test_broken_auditor_is_not_called_on_every_cycle(self):
        e = Env(); self.addCleanup(e.cleanup)
        eng = e.engine([e.agent("w", "writer.py", "ok", audit=False), e.agent("a", "nada.py", code=False)])
        e.mission([e.task()])
        for _ in range(8):
            eng.step()
        self.assertEqual(e.db.one("SELECT COUNT(*) n FROM audits")["n"], 2)


class ScannerAndVcsTests(unittest.TestCase):
    def test_secret_at_the_end_of_a_large_file_is_found(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "big.txt"), "w").write("x\n" * 1_500_000 + "k=ghp_" + "d" * 36)
        self.assertTrue(security.scan_tree(d))

    def test_more_sensitive_file_names(self):
        for n in (".netrc", ".npmrc", ".pypirc", "a.jks", "a.keystore"):
            self.assertTrue(vcs.SENSITIVE_NAME.match(n), n)

    def test_empty_list_of_files_commits_nothing(self):
        e = Env(); self.addCleanup(e.cleanup)
        e.g("checkout", "-qb", "motor/work")
        open(os.path.join(e.ws, "alheio.txt"), "w").write("x")
        head = e.g("rev-parse", "HEAD")
        self.assertEqual(vcs.commit(e.ws, "m", paths=[]), head)
        self.assertIn("alheio.txt", e.g("status", "--porcelain"))


class ControlUpsertTests(unittest.TestCase):
    def test_set_ctl_survives_a_concurrent_first_insert(self):
        path = os.path.join(tempfile.mkdtemp(), "m.db")
        a, b = Db(path), Db(path); self.addCleanup(a.close); self.addCleanup(b.close)
        real = a.cas

        def late(*args):                    # o outro processo insere entre o UPDATE e o INSERT
            r = real(*args); b.set_ctl("k", "outro"); return r
        a.cas = late
        a.set_ctl("k", "meu")
        self.assertEqual(b.get_ctl("k"), "meu")


class WindowsNameTests(unittest.TestCase):
    def test_trailing_dot_or_space_is_recognised_as_unsafe(self):
        for p in ("CLAUDE.md.", "docs /a.txt", "a/b. "):
            self.assertTrue(sandbox.unsafe_name(p), p)
        for p in ("CLAUDE.md", ".claude/x", "a/b~.txt"):
            self.assertFalse(sandbox.unsafe_name(p), p)


if __name__ == "__main__":
    unittest.main()
