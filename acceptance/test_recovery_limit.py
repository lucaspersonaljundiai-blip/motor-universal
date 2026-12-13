import unittest

from motor import watchdog
from tests.helpers import Env


class RecoveryLimitTests(unittest.TestCase):
    def test_task_that_keeps_dying_is_blocked_instead_of_looping(self):
        e = Env(); self.addCleanup(e.cleanup)
        e.mission([e.task("A")])
        tid = e.db.one("SELECT id FROM tasks")["id"]
        states = []
        for _ in range(3):
            self.assertTrue(watchdog.acquire(e.db, tid, "daemon", ttl=-1))     # daemon morto: lease já vencida
            watchdog.recover(e.db)
            states.append(e.db.one("SELECT state FROM tasks WHERE id=?", (tid,))["state"])
        self.assertEqual(states, ["ready", "ready", "blocked"])
        self.assertTrue(e.db.one("SELECT id FROM issues WHERE task_id=? AND state<>'resolved'", (tid,)))


if __name__ == "__main__":
    unittest.main()
