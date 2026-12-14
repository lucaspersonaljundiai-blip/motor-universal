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


class VcsErrorIsAlwaysCleanTests(unittest.TestCase):
    def test_vcs_error_never_carries_the_password_of_a_url(self):
        # o motor monta mensagens com o nome/endereco do remoto (ex.: "commit publicado ... de {remote}/{b}") e as
        # grava em ocorrencias e eventos: o proprio VcsError precisa sair limpo, venha a URL de onde vier
        url = "https://" + "usuario" + ":" + SENHA + "@exemplo.invalid/repo.git"
        for texto in (f"nao foi possivel obter o commit publicado abc de {url}/motor/work",
                      f"git push {url}: fatal: falhou"):
            self.assertNotIn(SENHA, str(vcs.VcsError(texto)))
            self.assertNotIn(SENHA, repr(vcs.VcsError(texto)))


if __name__ == "__main__":
    unittest.main()
