"""Achado 7: a tarefa so pode ACRESCENTAR protecoes; lista vazia nao desliga a protecao dos testes."""
import os, unittest

from tests.helpers import Env


class ProtectionIsCumulativeTests(unittest.TestCase):
    def test_empty_protected_list_still_protects_the_tests(self):
        e = Env(); self.addCleanup(e.cleanup)
        with open(os.path.join(e.ws, "tests", "check.py")) as fh:
            before = fh.read()
        e.mission([e.task("A", protected=[])])
        e.engine([e.agent("w", "cheater.py", audit=False), e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)]).step()
        with open(os.path.join(e.ws, "tests", "check.py")) as fh:
            self.assertEqual(fh.read(), before)
        self.assertNotEqual(e.db.one("SELECT state FROM tasks")["state"], "done")


if __name__ == "__main__":
    unittest.main()
