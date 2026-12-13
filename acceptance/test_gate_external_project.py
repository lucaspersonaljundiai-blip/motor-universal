"""Achado 5: projeto com remoto para publicar exige autorizacao, mesmo com o banco fora dele."""
import argparse, os, subprocess, tempfile, unittest
from unittest import mock

from motor import cli


class ExternalProjectGateTests(unittest.TestCase):
    def test_project_with_remote_and_central_db_is_gated(self):
        home = tempfile.mkdtemp(); work = os.path.join(home, "projeto")
        subprocess.run(["git", "init", "-q", "-b", "main", work], check=True)
        subprocess.run(["git", "-C", work, "remote", "add", "origin", os.path.join(home, "remoto.git")], check=True)
        with mock.patch.object(cli, "ROOT", tempfile.mkdtemp()), mock.patch.dict(os.environ, {"MOTOR_CFG": "{}"}):
            db, _, eng = cli.build(argparse.Namespace(db=os.path.join(home, "central.db"), workdir=work))
        db.close()
        self.assertEqual(eng.cfg.get("authz_repo"), "projeto")


if __name__ == "__main__":
    unittest.main()
