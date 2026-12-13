"""Prova ponta a ponta: UMA tarefa pequena e real até 'done' (executor Claude, auditor Codex, commit e push no remoto LOCAL).
Uso: py realtests/dev_e2e.py  (ambiente isolado em ~/motor-e2e; nada vai ao GitHub nem à produção)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dev_backlog as base

TEST = '''import contextlib, io, os, tempfile, unittest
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
'''

base.TEST_RELEASE_LIST = TEST
base.TASKS = [{"key": "AUTHZCLI", "title": "'authz revoke' com id que não é número explica o erro",
               "prompt": ("Em motor/cli.py, no comando 'authz revoke <id>': se <id> não for um número inteiro positivo, imprima em stderr uma "
                          "mensagem em português contendo a palavra 'número' e retorne código 2, sem revogar nada (hoje quebra com ValueError). "
                          "Id numérico continua funcionando como antes. Altere somente motor/cli.py, o mínimo possível. O teste "
                          "tests/test_dev_release_list.py já existe e NÃO pode ser alterado. Ao terminar responda apenas: FEITO"),
               "test_cmd": f'"{base.PY}" -m unittest tests.test_dev_release_list', "allowed_paths": ["motor/cli.py"],
               "prio": 1, "deps": [], "reqs": ["AUTHZCLI"]}]

if __name__ == "__main__":
    if "--home" not in sys.argv:
        sys.argv += ["--home", os.path.join(os.path.expanduser("~"), "motor-e2e")]
    base.main()
