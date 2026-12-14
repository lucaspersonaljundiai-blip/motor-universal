"""Lista de espera: gerada das ocorrencias, refeita quando mudam, carregada uma vez so, nada com pausa."""
import json, os, shutil, tempfile, unittest

from motor import backlog, issues
from motor.db import Db


class BacklogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db = Db(os.path.join(self.tmp, "m.db")); self.addCleanup(self.db.close)
        self.fila = os.path.join(self.tmp, "espera")
        self.media = issues.open_issue(self.db, "LACUNA", "coisa media", "media", owner="motor", fingerprint="a")
        self.critica = issues.open_issue(self.db, "ERRO", "coisa critica", "critica", owner="motor", fingerprint="b")
        issues.open_issue(self.db, "LACUNA", "so o Lucas", "critica", owner="lucas", fingerprint="c")

    def arquivos(self):
        return sorted(f for f in os.listdir(self.fila) if f.endswith(".json"))

    def test_ordered_by_severity_and_only_motor_issues(self):
        self.assertTrue(backlog.refazer(self.db, self.fila))
        self.assertEqual(self.arquivos(), [f"001-oc{self.critica}.json", f"002-oc{self.media}.json"])
        self.assertFalse(backlog.refazer(self.db, self.fila))        # nada mudou: nao refaz

    def test_new_issue_rebuilds_the_list(self):
        backlog.refazer(self.db, self.fila)
        nova = issues.open_issue(self.db, "ERRO", "nova alta", "alta", owner="motor", fingerprint="d")
        self.assertTrue(backlog.refazer(self.db, self.fila))
        self.assertEqual(self.arquivos()[1], f"002-oc{nova}.json")

    def test_loads_once_marks_in_progress_and_leaves_the_list(self):
        backlog.refazer(self.db, self.fila)
        mid = backlog.carregar_proxima(self.db, self.fila)
        self.assertIsNotNone(mid)
        self.assertEqual(self.db.one("SELECT state FROM issues WHERE id=?", (self.critica,))["state"], "in_progress")
        self.assertEqual(self.arquivos(), [f"002-oc{self.media}.json"])   # saiu da espera
        segunda = backlog.carregar_proxima(self.db, self.fila)           # embreagem dupla: a próxima já engatada
        self.assertIsNotNone(segunda)
        self.assertIsNone(backlog.carregar_proxima(self.db, self.fila))   # só uma engatada além da atual
        self.assertIn("ENGATADAS", open(os.path.join(self.fila, "LISTA.txt"), encoding="utf-8").read())
        spec = json.loads(self.db.one("SELECT spec FROM tasks ORDER BY id")["spec"])
        self.assertEqual(spec["issues"], [self.critica])

    def test_pause_loads_nothing(self):
        backlog.refazer(self.db, self.fila)
        self.db.set_ctl("paused", "1")
        self.assertIsNone(backlog.carregar_proxima(self.db, self.fila))

    def test_done_task_with_commit_resolves_the_issue(self):
        backlog.refazer(self.db, self.fila); backlog.carregar_proxima(self.db, self.fila)
        t = self.db.one("SELECT id FROM tasks ORDER BY id")["id"]
        self.db.update("tasks", t, state="done")
        issues.add_evidence(self.db, "commit", "sha=abc publicacao=True", t)
        backlog.fechar_resolvidas(self.db)
        self.assertEqual(self.db.one("SELECT state FROM issues WHERE id=?", (self.critica,))["state"], "resolved")


if __name__ == "__main__":
    unittest.main()


class PreparoTests(unittest.TestCase):
    def test_criteria_never_ask_for_report_or_new_test(self):
        # OC30 gastou 4 tentativas: o criterio pedia relatorio fora do escopo e teste novo (protegido)
        tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, tmp, True)
        db = Db(os.path.join(tmp, "m.db")); self.addCleanup(db.close)
        i = issues.open_issue(db, "ERRO", "achado x", "critica", owner="motor", fingerprint="e",
                              criteria="Correcao com teste que reproduz o cenario; relatorio em auditoria-motor/a.md")
        prompt = backlog.missao_de(db.one("SELECT * FROM issues WHERE id=?", (i,)))["tasks"][0]["prompt"]
        self.assertNotIn("auditoria-motor", prompt)
        self.assertIn("nao crie arquivos de teste", prompt)
        self.assertEqual(backlog.criterio_do_motor("Ajustar X"), "Ajustar X")

    def test_cited_files_go_into_the_prompt(self):
        m = backlog.missao_de({"id": 9, "descr": "falha em motor/adapters.py e motor/adapters.py", "criteria": "x"})
        self.assertIn("Comece por: motor/adapters.py.", m["tasks"][0]["prompt"])
