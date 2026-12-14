"""Achado 14: se o programa nao pode ser preso ao limitador de processos, ele nao roda solto."""
import os, sys, unittest
from unittest import mock

from motor import adapters, sandbox


@unittest.skipUnless(os.name == "nt", "Job Object so existe no Windows")
class JobRequiredTests(unittest.TestCase):
    def test_failure_to_assign_stops_the_program(self):
        with mock.patch.dict(adapters.ISOLATE, {"enabled": True}), \
                mock.patch.object(sandbox.JobObject, "assign", lambda self, p: False):
            r = adapters.run_monitored([sys.executable, "-c", "import time; time.sleep(5); print('solto')"], os.getcwd(),
                                       None, None, 30)
        self.assertFalse(r.ok)
        self.assertNotIn("solto", r.output)


if __name__ == "__main__":
    unittest.main()
