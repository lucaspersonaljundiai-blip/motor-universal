"""Ocorrencia 81: o auditor ve somente as mudancas da tarefa; sobra nao gravada de outra tarefa nao entra."""
import os, unittest

from tests.helpers import Env

AUDITOR = ("import sys\nsys.stdin.read()\n"
           "ok = open('base.txt').read() == 'original' and open('out.txt').read() == 'ok'\n"
           "print('VEREDITO: APROVADO' if ok else 'VEREDITO: REPROVADO')\n")


class AuditSeesOnlyTheTaskTests(unittest.TestCase):
    def test_uncommitted_change_from_elsewhere_is_not_shown_to_the_auditor(self):
        e = Env(); self.addCleanup(e.cleanup)
        with open(os.path.join(e.ws, "base.txt"), "w") as fh:
            fh.write("original")
        e.g("add", "base.txt"); e.g("commit", "-qm", "base.txt")
        with open(os.path.join(e.scripts, "strict.py"), "w") as fh:
            fh.write(AUDITOR)
        with open(os.path.join(e.ws, "base.txt"), "w") as fh:
            fh.write("sobra de outra tarefa")
        e.mission([e.task("A")])
        e.engine([e.agent("w", "writer.py", "ok", audit=False), e.agent("a", "strict.py", code=False)]).step()
        self.assertEqual(e.db.one("SELECT state FROM tasks")["state"], "done")
        with open(os.path.join(e.ws, "base.txt")) as fh:      # a sobra continua no projeto, intocada
            self.assertEqual(fh.read(), "sobra de outra tarefa")


if __name__ == "__main__":
    unittest.main()
