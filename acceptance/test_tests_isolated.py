"""Achado 1: os testes rodam codigo escrito pelo executor; esse codigo nao pode gravar no projeto real.
(Cobre caminhos relativos ao projeto. Caminhos absolutos dependem de conta separada: ocorrencia 40.)"""
import os, unittest

from tests.helpers import Env, PY

CODE = "open('tests/check.py','w').write('adulterado'); open('intruso.txt','w').write('x')"


class TestsRunOutsideTheProjectTests(unittest.TestCase):
    def test_code_imported_by_tests_cannot_write_into_the_project(self):
        e = Env(); self.addCleanup(e.cleanup)
        e.mission([e.task("A", test_cmd=f'"{PY}" -c "import mod"', allowed_paths=["mod.py"])])
        with open(os.path.join(e.ws, "tests", "check.py")) as fh:
            before = fh.read()
        e.engine([e.agent("w", "filewriter.py", f"mod.py={CODE}", audit=False),
                  e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)]).step()
        with open(os.path.join(e.ws, "tests", "check.py")) as fh:
            self.assertEqual(fh.read(), before)
        self.assertFalse(os.path.exists(os.path.join(e.ws, "intruso.txt")))


if __name__ == "__main__":
    unittest.main()
