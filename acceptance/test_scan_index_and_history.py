"""Ocorrência 34 (auditoria final 13/12): a varredura de segredos precisa olhar o que de fato vai ser gravado ou
publicado — o conteúdo no índice do git e cada commit intermediário —, não só o arquivo de trabalho ou a ponta final."""
import os, subprocess, unittest

from motor import vcs
from tests.helpers import Env, PY

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEGREDO = "k=ghp_" + "h" * 36


class ScanIndexAndHistoryTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        vcs.ensure_work_branch(self.e.ws, "motor/work")
        self.base = self.e.g("rev-parse", "HEAD")

    def escrever(self, nome, texto):
        open(os.path.join(self.e.ws, nome), "w").write(texto)

    def git(self, *a):
        return subprocess.run(["git", "-C", self.e.ws, *a], capture_output=True, text=True)

    def remoto_vazio(self):
        return subprocess.run(["git", "-C", self.e.remote, "for-each-ref"], capture_output=True, text=True).stdout.strip() == ""

    def test_commit_hook_reads_the_index_not_the_working_file(self):
        vcs.install_hooks(self.e.ws, ROOT, PY)
        self.escrever("s.txt", SEGREDO); self.e.g("add", "s.txt")
        self.escrever("s.txt", "limpo")                       # arquivo de trabalho limpo, índice com o segredo
        r = self.git("commit", "-qm", "x")
        self.assertNotEqual(r.returncode, 0, "o commit gravou o segredo que estava no índice")
        self.assertEqual(self.e.g("rev-parse", "HEAD"), self.base)

    def test_push_checks_every_intermediate_commit(self):
        self.escrever("s.txt", SEGREDO); self.e.g("add", "-A"); self.e.g("commit", "-qm", "com segredo")
        self.escrever("s.txt", "limpo"); self.e.g("add", "-A"); self.e.g("commit", "-qm", "apaga o segredo")
        ok, detalhe = vcs.push_and_confirm(self.e.ws)
        self.assertFalse(ok, "publicou um commit intermediário com segredo: " + detalhe)
        self.assertNotIn("ghp_", detalhe)
        self.assertTrue(self.remoto_vazio())

    def test_push_hook_checks_the_branch_actually_pushed(self):
        vcs.install_hooks(self.e.ws, ROOT, PY)
        self.e.g("checkout", "-q", "-b", "outra")
        self.escrever("s.txt", SEGREDO); self.e.g("add", "-A")
        self.e.g("-c", "core.hooksPath=/dev/null", "commit", "-qm", "segredo em outra branch")   # sem o hook de commit
        self.e.g("checkout", "-q", "motor/work")              # a branch atual está limpa
        r = self.git("push", "origin", "outra")
        self.assertNotEqual(r.returncode, 0, "o hook de push deixou publicar outra branch com segredo")
        self.assertTrue(self.remoto_vazio())

    def test_clean_history_still_publishes(self):
        self.escrever("a.txt", "ok"); self.e.g("add", "-A"); self.e.g("commit", "-qm", "limpo")
        ok, detalhe = vcs.push_and_confirm(self.e.ws)
        self.assertTrue(ok, detalhe)


if __name__ == "__main__":
    unittest.main()
