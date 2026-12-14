"""O motor segue o mapa: ao terminar tudo, carrega sozinho a proxima missao da fila, uma unica vez."""
import json, os, unittest

from tests.helpers import Env


class NextMissionFromQueueTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        self.queue = os.path.join(self.e.tmp, "fila"); os.makedirs(self.queue)
        with open(os.path.join(self.queue, "01.json"), "w") as fh:
            json.dump({"title": "da fila", "tasks": [self.e.task("A")]}, fh)
        self.eng = self.e.engine([self.e.agent("w", "writer.py", "ok", audit=False),
                                  self.e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)],
                                 queue_dir=self.queue)

    def missions(self):
        return self.e.db.one("SELECT COUNT(*) n FROM missions")["n"]

    def test_next_mission_is_loaded_and_run_once(self):
        for _ in range(4):
            self.eng.step()
        self.assertEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")
        self.assertEqual(self.missions(), 1)

    def test_paused_engine_loads_nothing(self):
        self.e.db.set_ctl("paused", "1")
        self.eng.step()
        self.assertEqual(self.missions(), 0)


if __name__ == "__main__":
    unittest.main()
