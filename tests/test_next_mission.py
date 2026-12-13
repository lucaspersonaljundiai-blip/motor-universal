import unittest

from tests.helpers import Env


class FinishedMissionDoesNotBlockTheNextTests(unittest.TestCase):
    def test_second_mission_runs_while_first_is_still_active_because_of_open_issues(self):
        e = Env(); self.addCleanup(e.cleanup)
        eng = e.engine([e.agent("w", "writer.py", "ok", audit=False),
                        e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)])
        first, _ = e.mission([e.task("A")])
        self.assertEqual(eng.step(), "concluida")
        second, _ = e.mission([e.task("B")])
        self.assertEqual(eng.step(), "concluida")
        self.assertEqual(e.db.one("SELECT state FROM tasks WHERE mission_id=?", (second,))["state"], "done")


if __name__ == "__main__":
    unittest.main()
