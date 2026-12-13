"""Em produção o daemon roda de uma release congelada: a porta de autorização tem de continuar ativa no repositório
que é dono do banco de estado, e só nele."""
import argparse, os, tempfile, unittest
from unittest import mock

from motor import cli


class GateUnderFrozenReleaseTests(unittest.TestCase):
    def build(self, workdir, db):
        with mock.patch.object(cli, "ROOT", tempfile.mkdtemp()), mock.patch.dict(os.environ, {"MOTOR_CFG": "{}"}):
            d, _, eng = cli.build(argparse.Namespace(db=db, workdir=workdir))
        d.close()
        return eng.cfg.get("authz_repo")

    def setUp(self):
        self.repo = os.path.join(tempfile.mkdtemp(), "meu-motor"); os.makedirs(os.path.join(self.repo, "state"))

    def test_gate_active_when_code_runs_from_elsewhere(self):
        self.assertEqual(self.build(self.repo, os.path.join(self.repo, "state", "motor.db")), "meu-motor")

    def test_isolated_environment_with_its_own_db_is_not_the_production_repo(self):
        home = tempfile.mkdtemp(); work = os.path.join(home, "work"); os.makedirs(work)
        self.assertIsNone(self.build(work, os.path.join(home, "dev.db")))


if __name__ == "__main__":
    unittest.main()
