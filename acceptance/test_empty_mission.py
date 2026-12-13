import unittest

from motor import planner
from tests.helpers import Env


class EmptyMissionTests(unittest.TestCase):
    def test_mission_without_tasks_is_a_problem_and_never_complete(self):
        e = Env(); self.addCleanup(e.cleanup)
        mid, problems = planner.create_mission(e.db, "faca algo util")
        self.assertTrue(problems)
        self.assertFalse(e.engine([]).coverage_audit(mid)["complete"])
        self.assertNotEqual(e.db.one("SELECT state FROM missions WHERE id=?", (mid,))["state"], "complete")


if __name__ == "__main__":
    unittest.main()
