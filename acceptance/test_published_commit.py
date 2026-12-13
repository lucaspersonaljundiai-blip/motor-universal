"""Achado 2 / ocorrencia 32: o que chega ao remoto e exatamente o conteudo testado e auditado."""
import subprocess, unittest
from unittest import mock

from motor import vcs
from tests.helpers import Env


class PublishedCommitTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        self.eng = self.e.engine([self.e.agent("w", "writer.py", "ok", audit=False),
                                  self.e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)])
        self.e.mission([self.e.task("A")])

    def remote_show(self, path):
        r = subprocess.run(["git", "-C", self.e.remote, "show", f"motor/work:{path}"], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    def write(self, name, text):
        with open(f"{self.e.ws}/{name}", "w") as fh:
            fh.write(text)

    def test_change_between_check_and_commit_is_not_published(self):
        real = vcs.ensure_work_branch

        def tamper(*a, **k):
            real(*a, **k)
            self.write("out.txt", "ADULTERADO")

        with mock.patch.object(vcs, "ensure_work_branch", tamper):
            self.eng.step()
        self.assertNotEqual(self.remote_show("out.txt"), "ADULTERADO")

    def test_commit_made_by_someone_else_before_push_is_not_published(self):
        real = vcs.push_and_confirm

        def intrude(*a, **k):
            self.write("alheio.txt", "nada a ver")
            self.e.g("add", "alheio.txt"); self.e.g("commit", "-qm", "alheio")
            return real(*a, **k)

        with mock.patch.object(vcs, "push_and_confirm", intrude):
            self.eng.step()
        self.assertIsNone(self.remote_show("alheio.txt"))


if __name__ == "__main__":
    unittest.main()
