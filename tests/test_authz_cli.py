import contextlib, io, os, tempfile, unittest
from motor import authz, cli
from motor.db import Db


class RevokeCli(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "m.db")
        db = Db(self.path); self.aid = authz.grant(db, "permissao", "x"); db.close()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["authz", *args, "--db", self.path])
        return code, out.getvalue(), err.getvalue()

    def revoked(self):
        db = Db(self.path); r = authz.listing(db)[0]["revoked"]; db.close(); return r

    def test_non_numeric_id_is_explained(self):
        code, _, err = self.run_cli("revoke", "abc")
        self.assertEqual(code, 2); self.assertIn("número", err); self.assertEqual(self.revoked(), 0)

    def test_valid_id_still_revokes(self):
        code, _, _ = self.run_cli("revoke", str(self.aid))
        self.assertEqual(code, 0); self.assertEqual(self.revoked(), 1)
