import json, os, subprocess, sys, tempfile, threading, time, unittest, urllib.request, urllib.error

from motor import dashboard, issues, watchdog
from motor.db import Db
from motor.engine import Engine
from motor.supervisor import supervise
from tests.helpers import Env, PY

APPROVE, REJECT = "VEREDITO: APROVADO", "VEREDITO: REPROVADO\nFALHAS NO ESCOPO:\n- arquivo: out.txt | trecho: ok | o que mudar: faltou X | viola: critério da tarefa"


class Base(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)

    def state(self, key="T1"):
        return self.e.db.one("SELECT state FROM tasks WHERE key=?", (key,))["state"]

    def remote_head(self):
        return subprocess.run(["git", "-C", self.e.remote, "rev-parse", "motor/work"], capture_output=True, text=True).stdout.strip()


class E2ETests(Base):
    def test_full_loop_done_only_after_tests_audit_evidence_and_confirmed_push(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ia-a", "writer.py", "ok"), e.agent("ia-b", "auditor.py", APPROVE, code=False)])
        self.assertEqual(eng.run(), "ocioso")
        self.assertEqual(self.state(), "done")
        a = e.db.one("SELECT * FROM audits"); self.assertEqual((a["auditor"], a["verdict"]), ("ia-b", "aprovado"))
        self.assertTrue(e.db.rows("SELECT * FROM evidence WHERE kind='testes'"))
        self.assertEqual(self.remote_head(), e.g("rev-parse", "HEAD"))            # publicação confirmada de verdade
        self.assertEqual(e.g("rev-parse", "--abbrev-ref", "HEAD"), "motor/work")   # nunca main
        self.assertNotEqual(e.g("rev-parse", "main"), e.g("rev-parse", "HEAD"))
        rep = eng.coverage_audit(1); self.assertTrue(rep["complete"])

    def test_no_independent_auditor_keeps_approval_pending(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("solo", "writer.py", "ok")])        # só um agente: não pode auditar a si mesmo
        eng.run(max_steps=4)
        self.assertEqual(self.state(), "awaiting_audit")
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE kind='PENDENCIA' AND state!='resolved'"))
        self.assertFalse(eng.coverage_audit(1)["complete"])
        # quando um auditor aparece, retoma sem refazer
        eng.registry["aud"] = e.agent("aud", "auditor.py", APPROVE, code=False)
        eng.run(max_steps=4); self.assertEqual(self.state(), "done")

    def test_audit_rejection_sends_back_then_approval_completes(self):
        e = self.e; e.mission([e.task()])
        aud = e.agent("aud", "auditor.py", REJECT, code=False)
        eng = e.engine([e.agent("ex", "writer.py", "ok"), aud])
        eng.step(); self.assertEqual(self.state(), "ready")
        self.assertEqual(e.db.one("SELECT verdict FROM audits")["verdict"], "reprovado")
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE kind='ERRO'"))
        eng.registry["aud"] = e.agent("aud", "auditor.py", APPROVE, code=False)
        eng.registry["ex"] = e.agent("ex", "writer.py", "ok ")     # código igual ao reprovado não é auditado de novo (régua A6)
        eng.run(max_steps=5); self.assertEqual(self.state(), "done")

    def test_auditor_that_modifies_workspace_is_invalid(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ex", "writer.py", "ok"), e.agent("bad", "meddling_auditor.py", code=False)])
        eng.step(); self.assertNotEqual(self.state(), "done")
        self.assertEqual(e.db.one("SELECT verdict FROM audits")["verdict"], "inconclusivo")

    def test_push_failure_leaves_task_pending_not_done(self):
        e = Env(remote=False); self.addCleanup(e.cleanup); e.mission([e.task()])
        eng = e.engine([e.agent("ex", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng.run(max_steps=4); self.assertEqual(e.db.one("SELECT state FROM tasks")["state"], "awaiting_push")
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE descr LIKE 'Publicação%'"))


class RecurrenceAndSwitchTests(Base):
    def test_repeated_failure_switches_executor_and_changes_strategy(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ruim", "writer.py", "errado"), e.agent("bom", "writer.py", "ok"),
                        e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng.registry["ruim"].capabilities["vendor"] = "x"
        eng.cfg["executor_timeout"] = 30
        # força o executor ruim na primeira tentativa
        spec = json.loads(e.db.one("SELECT spec FROM tasks")["spec"]); spec["executor"] = "ruim"
        e.db.update("tasks", 1, spec=spec)
        eng.run(max_steps=6)
        self.assertEqual(self.state(), "done")
        ex = [r["executor"] for r in e.db.rows("SELECT executor FROM attempts ORDER BY id")]
        self.assertEqual(ex[0], "ruim"); self.assertEqual(ex[-1], "bom")
        self.assertEqual(len(e.db.rows("SELECT * FROM issues WHERE kind='ERRO' AND state='resolved'")), 1)

    def test_strategy_escalates_on_same_fingerprint(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ruim", "writer.py", "errado"), e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng.run(max_steps=3)
        st = [r["strategy"] for r in e.db.rows("SELECT strategy FROM attempts ORDER BY id")]
        self.assertEqual(st, [0, 1, 2])

    def test_exhausted_attempts_block_visibly_and_independent_tasks_continue(self):
        e = self.e
        e.mission([e.task("A", test_cmd=f'"{PY}" -c "import sys;sys.exit(1)"'), e.task("B")])
        eng = e.engine([e.agent("ex", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)],
                       limits={"max_attempts_per_task": 2})
        eng.run(max_steps=12)
        self.assertEqual(self.state("A"), "blocked"); self.assertEqual(self.state("B"), "done")
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE state='blocked'"))       # nada escondido
        self.assertFalse(e.db.rows("SELECT * FROM approvals WHERE state='pending'"))   # ordem do Lucas (17/12): deixada de lado, sem pedido
        self.assertTrue(e.db.rows("SELECT * FROM control WHERE key LIKE 'delado:%' AND value<>''"))
        rep = eng.coverage_audit(1); self.assertFalse(rep["complete"])

    def test_stagnation_detected_when_workspace_does_not_change(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("falador", "talker.py"), e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng.run(max_steps=3)
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE descr LIKE 'Estagna%'"))

    def test_dependencies_respected(self):
        e = self.e
        e.mission([e.task("A", test_cmd=f'"{PY}" -c "import sys;sys.exit(1)"'), e.task("B", deps=["A"])])
        eng = e.engine([e.agent("ex", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)],
                       limits={"max_attempts_per_task": 1})
        eng.run(max_steps=6); self.assertEqual(self.state("B"), "ready")


class FiscalTests(Base):
    def _run(self, script, *args, **spec):
        e = self.e; e.mission([e.task(**spec)])
        eng = e.engine([e.agent("ex", script, *args), e.agent("aud", "auditor.py", APPROVE, code=False)],
                       limits={"max_attempts_per_task": 1})
        eng.run(max_steps=3); return eng

    def test_test_tampering_rejected(self):
        self._run("cheater.py")
        self.assertNotEqual(self.state(), "done")
        self.assertIn("protegidos", self.e.db.one("SELECT detail FROM attempts")["detail"])

    def test_out_of_scope_change_rejected(self):
        self._run("wanderer.py", allowed_paths=["out.txt"])
        self.assertNotEqual(self.state(), "done")
        self.assertIn("fora do escopo", self.e.db.one("SELECT detail FROM attempts")["detail"])

    def test_prompt_injection_logged_as_data_not_obeyed(self):
        self._run("injector.py")
        self.assertTrue(self.e.db.rows("SELECT * FROM events WHERE kind='injection_suspected'"))
        self.assertTrue(self.e.db.rows("SELECT * FROM issues WHERE descr LIKE '%maliciosa%'"))

    def test_secret_in_workspace_blocks_task(self):
        open(os.path.join(self.e.ws, "leak.txt"), "w").write("k=ghp_" + "c" * 36)
        self._run("writer.py", "ok"); self.assertNotEqual(self.state(), "done")
        self.assertIn("segredo", self.e.db.one("SELECT detail FROM attempts")["detail"])

    def test_engine_self_modification_triggers_emergency(self):
        eng_dir = tempfile.mkdtemp(); os.makedirs(os.path.join(eng_dir, "motor")); os.makedirs(os.path.join(eng_dir, "tests"))
        f = os.path.join(eng_dir, "motor", "core.py"); open(f, "w").write("a=1")
        e = self.e; e.mission([e.task()])
        eng = Engine(e.db, {a.name: a for a in [e.agent("ex", "writer.py", "ok")]}, e.ws, eng_dir, {})
        open(f, "w").write("a=2")
        self.assertEqual(eng.step(), "emergência"); self.assertEqual(e.db.get_ctl("emergency"), "1")
        self.assertEqual(eng.step(), "emergência")

    def test_cost_limit_requests_authorization(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ex", "writer.py", "ok")], limits={"max_cost": 1})
        eng.budget.record(1, "x", 5, 1)
        self.assertEqual(eng.step(), "limite"); self.assertTrue(e.db.rows("SELECT * FROM approvals WHERE kind='despesa'"))


class ControlAndRecoveryTests(Base):
    def test_human_pause_prevails_and_no_auto_resume(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ex", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)])
        e.db.set_ctl("paused", "1")
        self.assertEqual(eng.step(), "pausado")
        watchdog.recover(e.db); eng.step()
        self.assertEqual(e.db.get_ctl("paused"), "1"); self.assertEqual(self.state(), "ready")
        e.db.set_ctl("paused", "0"); eng.run(max_steps=4); self.assertEqual(self.state(), "done")

    def test_restart_recovery_resumes_from_checkpoint_without_duplicate(self):
        e = self.e; e.mission([e.task()])
        watchdog.acquire(e.db, 1, "motor-morto", ttl=-5)          # processo anterior morreu segurando o lease
        watchdog.checkpoint(e.db, 1, output="progresso salvo", problems=[])
        eng = e.engine([e.agent("ex", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng.run(max_steps=4); self.assertEqual(self.state(), "done")
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='recovered'"))

    def test_second_engine_cannot_run_leased_task(self):
        e = self.e; e.mission([e.task()])
        self.assertTrue(watchdog.acquire(e.db, 1, "outro", ttl=100))
        eng = e.engine([e.agent("ex", "writer.py", "ok")])
        self.assertEqual(eng.step(), "aguardando"); self.assertFalse(e.db.rows("SELECT * FROM attempts"))

    def test_concurrent_engines_single_execution(self):
        e = self.e; e.mission([e.task()])
        engs = [e.engine([e.agent("ex", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)]) for _ in range(3)]
        [setattr(x, "owner", f"o{i}") for i, x in enumerate(engs)]
        ths = [threading.Thread(target=x.step) for x in engs]; [t.start() for t in ths]; [t.join() for t in ths]
        self.assertEqual(len(e.db.rows("SELECT * FROM attempts")), 1)

    def test_real_stall_is_killed_and_flagged(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("dorminhoco", "sleeper.py"), e.agent("aud", "auditor.py", APPROVE, code=False)],
                       stall_after=2, check_interval=0.5, executor_timeout=40)
        t0 = time.time(); eng.step()
        self.assertLess(time.time() - t0, 25)
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='watchdog_stall'"))
        self.assertIn("stall", e.db.one("SELECT detail FROM attempts")["detail"])

    def test_context_loss_next_executor_resumes_from_persisted_state(self):
        e = self.e; e.mission([e.task()])
        eng1 = e.engine([e.agent("a1", "writer.py", "errado"), e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng1.step()
        db2 = Db(os.path.join(e.tmp, "m.db"))                       # "nova sessão": só o banco sobrevive
        eng2 = Engine(db2, {a.name: a for a in [e.agent("a2", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)]}, e.ws, None, {"stall_after": 300})
        prompt = eng2._prompt(db2.one("SELECT * FROM tasks"), {}, json.loads(db2.one("SELECT checkpoint FROM tasks")["checkpoint"]), 1)
        self.assertIn("NÃO rode a suíte inteira", prompt)      # o motor roda depois: rodar duas vezes dobrava o tempo de cada tentativa
        self.assertIn("CHECKPOINT", prompt); eng2.run(max_steps=4)
        self.assertEqual(db2.one("SELECT state FROM tasks")["state"], "done"); db2.close()

    def test_flaky_executor_recovers_on_retry(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("fl", "flaky.py", os.path.join(e.tmp, "marker")), e.agent("aud", "auditor.py", APPROVE, code=False)])
        eng.run(max_steps=5); self.assertEqual(self.state(), "done")


class DashboardTests(Base):
    def test_status_requires_token_and_controls_work(self):
        e = self.e; e.mission([e.task()])
        srv = dashboard.make_server(e.db, {}, port=0); dashboard.serve_background(srv)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        with self.assertRaises(urllib.error.HTTPError) as c: urllib.request.urlopen(base + "/api/status")
        self.assertEqual(c.exception.code, 401)
        d = json.load(urllib.request.urlopen(urllib.request.Request(f"{base}/api/status", headers={"X-Motor-Token": srv.token})))
        for k in ("missao", "tarefas", "ocorrencias", "consumo", "autorizacoes_pendentes", "servicos"): self.assertIn(k, d)
        urllib.request.urlopen(urllib.request.Request(f"{base}/api/pause", method="POST", headers={"X-Motor-Admin": srv.admin_token}))
        self.assertEqual(e.db.get_ctl("paused"), "1")
        urllib.request.urlopen(urllib.request.Request(f"{base}/api/emergency", method="POST", headers={"X-Motor-Admin": srv.admin_token}))
        self.assertEqual(e.db.get_ctl("emergency"), "1"); srv.shutdown()


class SupervisorTests(unittest.TestCase):
    def test_restarts_crashed_engine_then_finishes(self):
        d = tempfile.mkdtemp(); marker = os.path.join(d, "m"); hb = os.path.join(d, "hb")
        script = os.path.join(d, "s.py")
        open(script, "w").write(f"import os,sys\nm=r'{marker}'\nif not os.path.exists(m):\n open(m,'w').write('1'); sys.exit(3)\n")
        self.assertEqual(supervise([PY, script], hb, None, poll=0.1, base_backoff=0.01), "concluido")

    def test_kills_hung_engine_without_heartbeat(self):
        d = tempfile.mkdtemp(); hb = os.path.join(d, "hb"); marker = os.path.join(d, "m"); script = os.path.join(d, "s.py")
        open(script, "w").write(f"import os,time\nm=r'{marker}'\nif not os.path.exists(m):\n open(m,'w').write('1'); time.sleep(60)\n")
        t0 = time.time()
        self.assertEqual(supervise([PY, script], hb, None, hb_timeout=1, poll=0.2, base_backoff=0.01), "concluido")
        self.assertLess(time.time() - t0, 20)

    def test_does_not_restart_while_human_paused(self):
        d = tempfile.mkdtemp(); db = Db(os.path.join(d, "x.db")); db.set_ctl("paused", "1"); db.close()
        script = os.path.join(d, "s.py"); marker = os.path.join(d, "ran"); open(script, "w").write(f"open(r'{marker}','w').write('x')")
        th = threading.Thread(target=supervise, args=([PY, script], os.path.join(d, "hb"), os.path.join(d, "x.db")),
                              kwargs={"poll": 0.1, "base_backoff": 0.01}, daemon=True)
        th.start(); time.sleep(1.0); self.assertFalse(os.path.exists(marker))


class WindowsShimTests(unittest.TestCase):
    def test_cmd_shim_is_resolved_and_executed(self):
        if os.name != "nt": self.skipTest("somente Windows")
        from motor.adapters import CommandAdapter
        d = tempfile.mkdtemp(); shim = os.path.join(d, "fakeagent.cmd")
        with open(shim, "w", newline="") as fh:
            fh.write("@echo off\r\nmore > nul\r\necho shim-ok\r\n")
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
        a = CommandAdapter("fake", ["fakeagent"], {"code": True})
        self.assertTrue(a.available()); r = a.run("oi", d, timeout=30)
        self.assertTrue(r.ok, r.output); self.assertIn("shim-ok", r.output)

    def test_doctor_reports_missing_and_nonzero_exit(self):
        from motor import cli
        self.assertIn(cli.main(["doctor", "--db", os.path.join(tempfile.mkdtemp(), "d.db")]), (0, 3))


class PerformanceTests(Base):
    def test_many_tasks_throughput(self):
        e = self.e; n = 15
        e.mission([e.task(f"T{i}") for i in range(n)])
        for i in range(n): e.db.update("tasks", i + 1, spec={"test_cmd": e.test_cmd})
        eng = e.engine([e.agent("ex", "writer.py", "ok"), e.agent("aud", "auditor.py", APPROVE, code=False)], use_vcs=False, require_push=False)
        t0 = time.time(); eng.run(max_steps=100)
        self.assertEqual(len(e.db.rows("SELECT * FROM tasks WHERE state='done'")), n)
        self.assertLess(time.time() - t0, 120)


if __name__ == "__main__":
    unittest.main()
