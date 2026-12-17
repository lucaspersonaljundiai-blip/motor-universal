import json, subprocess, unittest

from motor import planner
from tests.helpers import Env, PY

APPROVE, REJECT = "VEREDITO: APROVADO", "VEREDITO: REPROVADO\nFALHAS NO ESCOPO:\n- arquivo: out.txt | trecho: ok | o que mudar: faltou X | viola: critério da tarefa"
EXISTS = lambda f: f'"{PY}" -c "import os,sys;sys.exit(0 if os.path.exists(\'{f}\') else 1)"'


class Provisional(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        e = self.e
        e.mission([e.task("A", test_cmd=EXISTS("a.txt")), e.task("B", test_cmd=EXISTS("b.txt"), deps=["A"])])

    def worker(self, *files, name="ex", every=False):
        return self.e.agent(name, "filewriter.py" if every else "stepwriter.py", *files)    # stepwriter: grava só o próximo arquivo ausente

    def st(self, k):
        return self.e.db.one("SELECT state FROM tasks WHERE key=?", (k,))["state"]

    def remote_branches(self):
        return subprocess.run(["git", "-C", self.e.remote, "for-each-ref"], capture_output=True, text=True).stdout.strip()

    def run_until_idle(self, eng, n=6):
        for _ in range(n):
            if eng.step() in ("pendente-externo", "ocioso"): break

    def test_dependent_proceeds_provisionally_without_auditor_and_nothing_is_published(self):
        e = self.e; eng = e.engine([self.worker("a.txt=1", "b.txt=2")])      # único agente: nenhuma auditoria independente possível
        self.run_until_idle(eng)
        self.assertEqual((self.st("A"), self.st("B")), ("awaiting_audit", "awaiting_audit"))
        self.assertTrue(e.db.rows("SELECT * FROM evidence WHERE kind='provisorio'"))
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='provisional_run'"))
        self.assertEqual(self.remote_branches(), "")                              # nada publicado
        self.assertFalse(e.db.rows("SELECT * FROM evidence WHERE kind='commit'"))

    def test_provisional_dependent_cannot_touch_files_of_unapproved_dependency(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=original")]), 2)       # A conclui o trabalho
        self.assertEqual(self.st("A"), "awaiting_audit")
        eng = e.engine([self.worker("a.txt=ADULTERADO", "b.txt=2", every=True)])
        eng.step()
        self.assertEqual(open(f"{e.ws}/a.txt").read(), "original")             # arquivo da dependência protegido
        self.assertNotEqual(self.st("B"), "done")
        a = e.db.rows("SELECT outcome,detail FROM attempts WHERE task_id=2 ORDER BY id")[-1]
        self.assertNotEqual(a["outcome"], "ok"); self.assertIn("a.txt", a["detail"])

    def test_queue_resumes_by_itself_when_auditor_returns_and_commits_are_per_task(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")]))
        aud = e.agent("aud", "auditor.py", APPROVE, code=False)
        eng = e.engine([self.worker("a.txt=1", "b.txt=2"), aud])               # auditor disponível de novo, sem comando humano
        self.assertEqual(eng.run(), "ocioso")
        self.assertEqual((self.st("A"), self.st("B")), ("done", "done"))
        files = lambda rev: set(e.g("show", "--name-only", "--format=", rev).split())
        self.assertEqual(files("HEAD"), {"b.txt"}); self.assertEqual(files("HEAD~1"), {"a.txt"})      # A commitada antes; B depois, so os seus
        self.assertEqual(subprocess.run(["git", "-C", e.remote, "rev-parse", "motor/work"], capture_output=True, text=True).stdout.strip(), e.g("rev-parse", "HEAD"))

    def test_dependent_is_never_finalized_before_its_dependency(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")]))
        eng = e.engine([self.worker("a.txt=1", "b.txt=2"), e.agent("aud", "auditor.py", REJECT, code=False)])
        eng.step()                                                              # reprova A
        self.assertNotEqual(self.st("B"), "done")
        self.assertFalse(e.db.rows("SELECT * FROM audits WHERE task_id=2 AND verdict='aprovado'"))

    def test_audit_rejection_invalidates_provisional_dependent_for_retest(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")]))
        eng = e.engine([self.worker("a.txt=1", "b.txt=2"), e.agent("aud", "auditor.py", REJECT, code=False)])
        self.assertEqual(eng.step(), "auditoria-reprovada")
        self.assertEqual((self.st("A"), self.st("B")), ("ready", "ready"))
        self.assertTrue(e.db.rows("SELECT * FROM evidence WHERE task_id=2 AND kind='invalidado'"))
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='provisional_invalidated'"))
        self.assertEqual(e.db.get_ctl("prov:2"), "")

    def test_disabled_flag_restores_strict_waiting(self):
        e = self.e
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2")], provisional=False))
        self.assertEqual((self.st("A"), self.st("B")), ("awaiting_audit", "ready"))

    def test_chain_invalidation_is_recursive(self):
        e = self.e
        e.mission([e.task("C", test_cmd=EXISTS("c.txt"), deps=["B"])]) if False else None
        db = e.db
        mid = db.one("SELECT id FROM missions")["id"]
        db.insert("tasks", mission_id=mid, key="C", title="c", spec=json.dumps({"test_cmd": EXISTS("c.txt")}), deps=json.dumps(["B"]),
                  reqs=json.dumps(["C"]), prio=3, state="ready", checkpoint="{}", updated=0)
        self.run_until_idle(e.engine([self.worker("a.txt=1", "b.txt=2", "c.txt=3")]), 8)
        self.assertEqual((self.st("A"), self.st("B"), self.st("C")), ("awaiting_audit",) * 3)
        eng = e.engine([self.worker("a.txt=1", "b.txt=2", "c.txt=3"), e.agent("aud", "auditor.py", REJECT, code=False)])
        eng.step()
        self.assertEqual((self.st("A"), self.st("B"), self.st("C")), ("ready",) * 3)


if __name__ == "__main__":
    unittest.main()


class EffectiveProgress(unittest.TestCase):
    def setUp(self):
        import time
        from motor import activity
        self.a, self.time = activity, time
        self.e = Env(); self.addCleanup(self.e.cleanup)

    def test_no_active_mission_is_no_backlog(self):
        self.assertEqual(self.a.effective_progress(self.e.db)["continuidade"], "sem_backlog")

    def test_ready_task_with_no_artifacts_is_flagged_as_defect(self):
        e = self.e; e.mission([e.task("A", test_cmd=EXISTS("a.txt"))])
        p = self.a.effective_progress(e.db)
        self.assertEqual(p["continuidade"], "DEFEITO_parado_com_trabalho_disponivel"); self.assertEqual(p["tarefas_prontas"], 1)

    def test_real_run_produces_checkpoints_tests_and_counts_as_progress(self):
        e = self.e; e.mission([e.task("A", test_cmd=EXISTS("a.txt"))])
        e.engine([e.agent("ex", "filewriter.py", "a.txt=1")]).step()
        p = self.a.effective_progress(e.db)
        self.assertEqual(p["continuidade"], "progredindo"); self.assertIn("teste", p["artefatos_na_janela"])

    def test_known_block_waiting_for_auditor_is_not_a_defect_and_lists_the_block(self):
        e = self.e; e.mission([e.task("A", test_cmd=EXISTS("a.txt"))])
        e.engine([e.agent("ex", "filewriter.py", "a.txt=1")]).step()           # A -> awaiting_audit (sem auditor)
        p = self.a.effective_progress(e.db, now=self.time.time() + 10 ** 5)    # muito tempo depois, sem novos artefatos
        self.assertEqual(p["continuidade"], "bloqueio_conhecido_aguardando_recurso")
        self.assertEqual(p["bloqueios_conhecidos"][0]["tipo"], "auditoria_independente_pendente")

    def test_live_agent_process_without_effective_progress_is_not_work(self):
        e = self.e; e.mission([e.task("A", test_cmd=EXISTS("a.txt"))])
        s = self.a.snapshot(e.ws, e.db, window=10, procs={"claude.exe": 1}, now=self.time.time() + 10 ** 5)
        self.assertEqual(s["estado"], "processo_vivo_sem_progresso_efetivo")

    def test_unavailable_auditor_is_not_retried_while_blocked(self):
        e = self.e; e.mission([e.task("A", test_cmd=EXISTS("a.txt"))])
        marker = f"{e.tmp}/auditor_called.txt"
        e.engine([e.agent("ex", "filewriter.py", "a.txt=1")]).step()
        e.db.set_ctl("unavail:aud", str(self.time.time() + 3600))             # cota esgotada: indisponivel por 1 h
        sc = f"{e.tmp}/aud.py"; open(sc, "w").write(f"open(r'{marker}','a').write('x')\nprint('VEREDITO: APROVADO')\n")
        from motor.adapters import CommandAdapter
        aud = CommandAdapter("aud", [PY, sc], {"code": False, "audit": True, "vendor": "aud"})
        eng = e.engine([e.agent("ex", "filewriter.py", "a.txt=1"), aud])
        for _ in range(5): eng.step()
        import os
        self.assertFalse(os.path.exists(marker), "tentou auditar com auditor sabidamente indisponivel")
        self.assertEqual(e.db.one("SELECT state FROM tasks WHERE key='A'")["state"], "awaiting_audit")
