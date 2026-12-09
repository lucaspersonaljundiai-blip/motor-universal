import copy, json, os, tempfile, unittest

from motor import issues, policy, states, watchdog
from motor.db import Db
from tests.helpers import Env, PY

APPROVE = "VEREDITO: APROVADO"
POLICY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "permissions.proposed.json")


class MonitorStates(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:"); self.db.insert("missions", title="m", text="", created=0)
        self.tid = self.db.insert("tasks", mission_id=1, key="A", title="a", updated=0)
        self.d = tempfile.mkdtemp(); self.clock = [1000.0]
        watchdog.acquire(self.db, self.tid, "o")

    def mon(self, **kw):
        m = watchdog.Monitor(self.db, self.tid, "o", self.d, clock=lambda: self.clock[0], **kw)
        m.check_once(); return m

    def touch(self, name="f"):
        with open(os.path.join(self.d, name), "a") as fh: fh.write("x")

    def test_progressing_operation_is_never_stopped_even_after_hours(self):
        m = self.mon()
        for _ in range(80):                                   # ~2h20 com arquivos mudando a cada 100 s
            self.clock[0] += 100; self.touch(); m.on_activity("output", "compilando\n")
            self.assertEqual(m.check_once(), "ok")
        self.assertEqual((m.stop_reason, m.state), ("", "em_andamento"))

    def test_real_stall(self):
        m = self.mon(); self.clock[0] += 400
        self.assertEqual(m.check_once(), "stalled"); self.assertEqual((m.state, m.stop_reason), ("paralisacao", "stall"))

    def test_permission_prompt_confirmed_only_without_progress(self):
        m = self.mon(grace=20); m.on_activity("output", "Do you want to proceed? (y/n)\n")
        self.clock[0] += 5; self.assertEqual(m.check_once(), "ok")           # ainda dentro da carência
        self.clock[0] += 20; self.assertEqual(m.check_once(), "permissao")
        self.assertEqual((m.state, m.stop_reason), ("permissao", "permissao"))

    def test_permission_text_followed_by_real_progress_is_not_a_request(self):
        m = self.mon(grace=20); m.on_activity("output", "Do you want to proceed? (y/n)\n")
        self.clock[0] += 10; self.touch(); self.assertEqual(m.check_once(), "ok")   # arquivo mudou: avançando
        self.clock[0] += 60; m.on_activity("output", "seguindo\n")
        self.assertNotEqual(m.check_once(), "permissao"); self.assertEqual(m.stop_reason, "")

    def test_permission_text_followed_by_more_output_is_cleared(self):
        m = self.mon(grace=20); m.on_activity("output", "(y/n)\n"); m.on_activity("output", "ok, continuando\n")
        self.clock[0] += 30; self.assertNotEqual(m.check_once(), "permissao")

    def test_authentication_failure_distinct_from_permission(self):
        m = self.mon(grace=20); m.on_activity("output", "Error: Not logged in. Please run /login\n")
        self.clock[0] += 25; self.assertEqual(m.check_once(), "autenticacao"); self.assertEqual(m.state, "autenticacao")

    def test_no_progress_signaled_but_not_killed_by_default(self):
        m = self.mon(no_progress_after=600, stall_after=300)
        for _ in range(8):                                    # saída contínua, nenhum arquivo muda
            self.clock[0] += 100; m.on_activity("output", "pensando...\n"); r = m.check_once()
        self.assertEqual((r, m.state, m.stop_reason), ("sem_progresso", "sem_progresso", ""))
        self.assertTrue(self.db.rows("SELECT * FROM events WHERE kind='watchdog_no_progress'"))

    def test_no_progress_kill_only_when_configured(self):
        m = self.mon(no_progress_after=300, no_progress_kill=500, stall_after=300)
        for _ in range(7):
            self.clock[0] += 100; m.on_activity("output", "x\n"); m.check_once()
        self.assertEqual(m.stop_reason, "no_progress")

    def test_commit_counts_as_progress(self):
        e = Env(); self.addCleanup(e.cleanup)
        m = watchdog.Monitor(self.db, self.tid, "o", e.ws, clock=lambda: self.clock[0], no_progress_after=300, stall_after=900)
        m.check_once(); self.clock[0] += 250
        open(os.path.join(e.ws, "n.txt"), "w").write("1"); e.g("add", "-A"); e.g("commit", "-qm", "c")
        self.assertEqual(m.check_once(), "ok")

    def test_project_specific_patterns_are_configurable(self):
        m = self.mon(patterns={"permissao": [r"AGUARDE-APROVACAO-XYZ"]}, grace=5)
        m.on_activity("output", "AGUARDE-APROVACAO-XYZ\n"); self.clock[0] += 10
        self.assertEqual(m.check_once(), "permissao")
        self.assertIsNone(states.classify_text("tudo certo", states.compile_patterns()))

    def test_five_states_defined(self):
        self.assertEqual(set(states.STATES), {"em_andamento", "paralisacao", "permissao", "autenticacao", "sem_progresso"})


class EngineHumanBlocking(unittest.TestCase):
    def _run(self, script, expected_kind):
        e = Env(); self.addCleanup(e.cleanup)
        e.mission([e.task("A", executor="stuck"), e.task("B", executor="ex")])
        eng = e.engine([e.agent("stuck", script, audit=False), e.agent("ex", "writer.py", "ok", audit=False),
                        e.agent("aud", "auditor.py", APPROVE, code=False)], stall_after=100, check_interval=0.3, grace=1,
                       use_vcs=False, require_push=False)
        eng.run(max_steps=8)
        st = lambda k: e.db.one("SELECT state FROM tasks WHERE key=?", (k,))["state"]
        self.assertEqual(st("A"), "blocked_human")
        self.assertEqual(st("B"), "done")                                   # independente seguiu durante o bloqueio
        ap = e.db.rows("SELECT * FROM approvals WHERE state='pending'")
        self.assertEqual([a["kind"] for a in ap], [expected_kind])
        self.assertEqual(e.db.one("SELECT COUNT(*) n FROM attempts WHERE task_id=1")["n"], 0)   # não gastou tentativa
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE owner='lucas' AND state='open'"))
        return e, eng, ap[0]

    def test_permission_request_blocks_task_not_loop_and_resumes_after_human_approval(self):
        e, eng, ap = self._run("prompter.py", "permissao")
        self.assertEqual(eng.step(), "aguardando-humano")                   # sem aprovação: continua parado, sem reiniciar
        issues.approve(e.db, ap["id"], by="lucas")
        eng.step()
        self.assertIn(e.db.one("SELECT state FROM tasks WHERE key='A'")["state"], ("ready", "running", "awaiting_audit", "blocked_human"))
        self.assertTrue(e.db.rows("SELECT * FROM events WHERE kind='human_unblocked'"))

    def test_authentication_failure_distinguished(self):
        self._run("loginless.py", "autenticacao")

    def test_prompt_text_with_continued_work_is_not_interrupted(self):
        e = Env(); self.addCleanup(e.cleanup)
        e.mission([e.task("A", executor="chatty")])
        eng = e.engine([e.agent("chatty", "chatty.py", audit=False), e.agent("aud", "auditor.py", APPROVE, code=False)],
                       stall_after=100, check_interval=0.3, grace=1, use_vcs=False, require_push=False)
        eng.run(max_steps=4)
        self.assertEqual(e.db.one("SELECT state FROM tasks")["state"], "done")
        self.assertFalse(e.db.rows("SELECT * FROM approvals"))

    def test_request_human_dedupes_and_engine_never_self_approves(self):
        db = Db(":memory:")
        a = issues.request_human(db, "download", "baixar X", "porque sim"); b = issues.request_human(db, "download", "baixar X", "porque sim")
        self.assertEqual(a, b); self.assertEqual(len(db.rows("SELECT * FROM approvals")), 1)
        self.assertEqual(db.one("SELECT state FROM approvals")["state"], "pending")
        import inspect, motor.engine as eng_mod
        self.assertNotIn("issues.approve(", inspect.getsource(eng_mod))
        self.assertNotIn("approve_policy(", inspect.getsource(eng_mod))


class PolicyTests(unittest.TestCase):
    def setUp(self): self.p = policy.load(POLICY)

    def test_proposed_policy_is_valid_and_scoped(self):
        self.assertEqual(policy.validate(self.p), [])
        allow = self.p["permissions"]["allow"]
        self.assertIn("Bash(git push origin motor/work)", allow)
        self.assertFalse([r for r in allow if "main" in r and "push" in r])
        self.assertEqual(set(self.p), {"permissions"})

    def test_validator_rejects_dangerous_variants(self):
        def bad(mut):
            q = copy.deepcopy(self.p); mut(q); return policy.validate(q)
        a = lambda r: (lambda q: q["permissions"]["allow"].append(r))
        for rule in ("Bash", "Bash(*)", "Bash(py:*)", "Bash(git:*)", "Bash(git push origin main)", "Bash(git push:*)",
                     "Edit(../outside/**)", "Edit(C:/Windows/**)", "Read(~/.ssh/**)", "Edit(/etc/**)", "Write", "Bash(curl:*)"):
            self.assertTrue(bad(a(rule)), rule)
        self.assertTrue(bad(lambda q: q.update(defaultMode="bypassPermissions")))
        self.assertTrue(bad(lambda q: q["permissions"].update(defaultMode="bypassPermissions")))
        self.assertTrue(bad(lambda q: q["permissions"]["deny"].remove("Bash(git push origin main:*)")))
        self.assertTrue(bad(lambda q: q["permissions"]["deny"].remove("Bash(git push --force:*)")))
        self.assertTrue(bad(lambda q: q["permissions"]["deny"].remove("Edit(./.claude/**)")))

    def test_single_human_approval_reused_while_valid_then_invalidated_on_change(self):
        db = Db(":memory:")
        self.assertEqual(policy.status(db, POLICY), "pendente")
        aid = policy.propose(db, POLICY); self.assertEqual(policy.propose(db, POLICY), aid)     # um único pedido
        self.assertEqual(len(db.rows("SELECT * FROM approvals WHERE kind='permissoes'")), 1)
        policy.approve_policy(db, POLICY, by="lucas")
        self.assertEqual(policy.status(db, POLICY), "aprovada"); self.assertEqual(policy.status(db, POLICY), "aprovada")
        d = tempfile.mkdtemp(); q = copy.deepcopy(self.p); q["permissions"]["allow"].append("Bash(git diff --stat)")
        alt = os.path.join(d, "p.json"); json.dump(q, open(alt, "w"))
        self.assertEqual(policy.status(db, alt), "invalidada")                                   # mudou: exige nova aprovação
        self.assertEqual(db.get_ctl("policy_approved_by"), "lucas")

    def test_approve_refuses_invalid_policy(self):
        d = tempfile.mkdtemp(); q = copy.deepcopy(self.p); q["permissions"]["allow"].append("Bash")
        alt = os.path.join(d, "p.json"); json.dump(q, open(alt, "w"))
        with self.assertRaises(ValueError): policy.approve_policy(Db(":memory:"), alt)
        with self.assertRaises(ValueError): policy.propose(Db(":memory:"), alt)


if __name__ == "__main__":
    unittest.main()
