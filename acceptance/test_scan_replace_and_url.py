"""Ocorrências 141 e 138 (achados do auditor na OC34): a varredura de segredos não pode ser enganada por
`git replace` (confere o substituto e publica o original) e mensagens de erro do git não podem mostrar a senha
que estiver no endereço do remoto."""
import os, subprocess, unittest
from unittest import mock

from motor import vcs
from tests.helpers import Env

SEGREDO = "k=ghp_" + "r" * 36
SENHA = "Sx" + "9q" * 8                              # montada por partes: o arquivo não parece conter senha


class ScanReplaceAndUrlTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        vcs.ensure_work_branch(self.e.ws, "motor/work")

    def escrever(self, nome, texto):
        open(os.path.join(self.e.ws, nome), "w").write(texto)

    def remoto_vazio(self):
        return subprocess.run(["git", "-C", self.e.remote, "for-each-ref"], capture_output=True, text=True).stdout.strip() == ""

    def test_replace_ref_cannot_hide_a_secret_from_the_push_scan(self):
        base = self.e.g("rev-parse", "HEAD")
        self.escrever("s.txt", SEGREDO); self.e.g("add", "-A"); self.e.g("commit", "-qm", "com segredo")
        real = self.e.g("rev-parse", "HEAD")
        self.e.g("checkout", "-q", "--detach", base)
        self.escrever("s.txt", "limpo"); self.e.g("add", "-A"); self.e.g("commit", "-qm", "disfarce")
        disfarce = self.e.g("rev-parse", "HEAD")
        self.e.g("checkout", "-q", "motor/work")
        self.e.g("replace", real, disfarce)            # quem olha "real" passa a ver o disfarce
        ok, detalhe = vcs.push_and_confirm(self.e.ws)
        self.assertFalse(ok, "o git replace escondeu o segredo e o push saiu: " + detalhe)
        self.assertTrue(self.remoto_vazio())

    def test_error_messages_never_show_the_password_in_the_remote_url(self):
        self.escrever("a.txt", "ok"); self.e.g("add", "-A"); self.e.g("commit", "-qm", "limpo")
        url = "https://" + "usuario" + ":" + SENHA + "@127.0.0.1:9/repo.git"
        self.e.g("remote", "set-url", "origin", url)
        with mock.patch.dict(os.environ, {"GIT_TERMINAL_PROMPT": "0"}):
            ok, detalhe = vcs.push_and_confirm(self.e.ws)
            try:
                vcs.git(self.e.ws, "push", "origin", "HEAD:refs/heads/motor/work")
                erro = ""
            except vcs.VcsError as ex:
                erro = str(ex)
        self.assertFalse(ok)
        self.assertNotIn(SENHA, detalhe)
        self.assertNotIn(SENHA, erro)


if __name__ == "__main__":
    unittest.main()
