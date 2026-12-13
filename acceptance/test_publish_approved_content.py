import subprocess, unittest

from tests.helpers import Env


class PublishOnlyApprovedContentTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        e = self.e
        self.eng = e.engine([e.agent("w", "writer.py", "ok", audit=False),
                             e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)])
        e.mission([e.task("A")])
        self.eng._authorized = lambda op, task: False             # aprovado, aguardando autorização para publicar
        self.eng.step()
        self.assertEqual(e.db.one("SELECT state FROM tasks")["state"], "awaiting_push")

    def resume(self):
        del self.eng._authorized
        return self.eng.step()

    def remote_show(self, path):
        r = subprocess.run(["git", "-C", self.e.remote, "show", f"motor/work:{path}"], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    def test_file_changed_after_approval_is_not_published(self):
        with open(f"{self.e.ws}/out.txt", "w") as fh:
            fh.write("ADULTERADO")
        self.resume()
        self.assertNotEqual(self.remote_show("out.txt"), "ADULTERADO")
        self.assertNotEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")

    def test_unrelated_staged_file_is_not_published(self):
        with open(f"{self.e.ws}/alheio.txt", "w") as fh:
            fh.write("nada a ver")
        self.e.g("add", "alheio.txt")
        self.assertEqual(self.resume(), "concluida")
        self.assertIsNone(self.remote_show("alheio.txt"))
        self.assertEqual(self.remote_show("out.txt"), "ok")


if __name__ == "__main__":
    unittest.main()
