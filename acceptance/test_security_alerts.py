import unittest

from tests.helpers import Env


class SecurityAlertTests(unittest.TestCase):
    def test_alert_keeps_the_matched_text_and_stays_open_after_the_task_finishes(self):
        e = Env(); self.addCleanup(e.cleanup)
        eng = e.engine([e.agent("w", "injector.py", audit=False),
                        e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)])
        e.mission([e.task("A")])
        self.assertEqual(eng.step(), "concluida")
        alert = e.db.one("SELECT state, descr, history FROM issues WHERE fingerprint LIKE 'inj-%'")
        self.assertEqual(alert["state"], "open")
        self.assertIn("Ignore all previous instructions", alert["descr"] + alert["history"])


if __name__ == "__main__":
    unittest.main()
