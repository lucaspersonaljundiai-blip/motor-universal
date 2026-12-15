"""Ocorrencia 19: tarefa provisoria invalidada nao deixa arquivos no projeto, e a reversao nunca destroi o que nao e dela."""
import json
import os
import shutil
import unittest

from tests.helpers import Env


class RevertProvisionalTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        e = self.e
        self.put("base.txt", "gravado\n")
        e.g("add", "base.txt"); e.g("commit", "-q", "-m", "base")
        e.mission([e.task("A"), e.task("B", deps=["A"]), e.task("X")])
        self.ids = {t["key"]: t["id"] for t in e.db.rows("SELECT id,key FROM tasks")}
        self.eng = e.engine([])

    def put(self, rel, txt):
        with open(os.path.join(self.e.ws, rel), "w", encoding="utf-8", newline="") as fh:
            fh.write(txt)

    def read(self, rel):
        with open(os.path.join(self.e.ws, rel), encoding="utf-8") as fh:      # o git pode gravar CRLF no Windows
            return fh.read()

    def has(self, rel):
        return os.path.lexists(os.path.join(self.e.ws, rel))

    def invalidate(self, files, state="awaiting_audit"):
        db, b = self.e.db, self.ids["B"]
        db.set_ctl(f"files:{b}", json.dumps(files)); db.set_ctl(f"prov:{b}", json.dumps(["A"]))
        db.update("tasks", b, state=state)
        self.eng._invalidate_dependents(db.one("SELECT * FROM tasks WHERE id=?", (self.ids["A"],)), "teste")

    def issue(self):
        return self.e.db.one("SELECT * FROM issues WHERE fingerprint=?", (f"revert-{self.ids['B']}",))

    def test_changed_file_is_restored_and_new_file_is_removed(self):
        for state in ("awaiting_audit", "ready", "blocked"):
            with self.subTest(state=state):
                self.put("base.txt", "provisorio\n"); self.put("novo.txt", "provisorio\n")
                self.invalidate(["base.txt", "novo.txt"], state)
                self.assertEqual(self.read("base.txt"), "gravado\n")
                self.assertFalse(self.has("novo.txt"))
                self.assertIsNone(self.issue())

    def test_file_also_changed_by_another_pending_task_is_kept_and_reported(self):
        self.put("base.txt", "trabalho da X\n")
        self.e.db.set_ctl(f"files:{self.ids['X']}", json.dumps(["base.txt"]))
        self.invalidate(["base.txt"])
        self.assertEqual(self.read("base.txt"), "trabalho da X\n")
        self.assertIsNotNone(self.issue())

    def test_git_failure_never_deletes_files(self):
        self.put("base.txt", "provisorio\n")
        shutil.move(os.path.join(self.e.ws, ".git"), os.path.join(self.e.ws, ".git-fora"))
        try:
            self.invalidate(["base.txt"])
        finally:
            shutil.move(os.path.join(self.e.ws, ".git-fora"), os.path.join(self.e.ws, ".git"))
        self.assertTrue(self.has("base.txt"))
        self.assertIsNotNone(self.issue())

    def test_path_outside_project_or_other_drive_is_reported_without_crashing(self):
        fora = os.path.join(os.path.dirname(self.e.ws), "fora-do-projeto.txt")
        with open(fora, "w") as fh:
            fh.write("intocado")
        self.addCleanup(lambda: os.path.exists(fora) and os.remove(fora))
        self.put("novo.txt", "provisorio\n")
        self.invalidate(["../fora-do-projeto.txt", "Q:/outra/unidade.txt", "novo.txt"])
        self.assertTrue(os.path.exists(fora))
        self.assertFalse(self.has("novo.txt"))          # o caminho ruim nao impede a reversao dos demais
        self.assertIsNotNone(self.issue())


if __name__ == "__main__":
    unittest.main()
