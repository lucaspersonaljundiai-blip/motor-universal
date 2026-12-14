"""A saída dos testes é gravada enquanto eles rodam, sem segredos, e o resultado não muda."""
import json, os, tempfile, unittest

from motor import adapters
from tests.helpers import Env, PY


class LiveTestLogTests(unittest.TestCase):
    def test_secret_split_across_writes_is_redacted(self):
        path = os.path.join(tempfile.mkdtemp(), "t.log")
        log = adapters.LiveLog(path, "cmd")
        log.write("k=" + "gh" + "p_" + "d" * 18)
        log.write("d" * 18 + "\\n")
        with open(path, encoding="utf-8") as fh:
            self.assertNotIn("d" * 36, fh.read())

    def test_engine_writes_the_test_output(self):
        e = Env(); self.addCleanup(e.cleanup)
        path = os.path.join(e.tmp, "ao-vivo.log")
        e.mission([e.task("A", test_cmd=f'"{PY}" -c "print(12345)"')])
        e.engine([e.agent("w", "writer.py", "ok", audit=False),
                  e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)], test_log=path).step()
        with open(path, encoding="utf-8") as fh:
            self.assertIn("12345", fh.read())


if __name__ == "__main__":
    unittest.main()
