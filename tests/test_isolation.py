"""As 5 garantias: isolamento, restrição de arquivos, segredos em commit/push, dependências, imutabilidade de permissões."""
import copy, json, os, subprocess, sys, tempfile, time, unittest

from motor import adapters, deps, policy, sandbox, security, vcs
from motor.db import Db
from tests.helpers import Env, PY

APPROVE = "VEREDITO: APROVADO"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def alive(pid):
    r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in r.stdout


def wait_dead(pid, secs=10):
    end = time.time() + secs
    while time.time() < end:
        if not alive(pid):
            return True
        time.sleep(0.2)
    return False


@unittest.skipUnless(os.name == "nt", "Job Object é Windows")
class JobObjectTests(unittest.TestCase):
    def test_closing_job_kills_whole_tree(self):
        d = tempfile.mkdtemp(); pidf = os.path.join(d, "pid")
        code = ("import subprocess,sys,time\nc=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)'])\n"
                f"open(r'{pidf}','w').write(str(c.pid))\ntime.sleep(120)\n")
        job = sandbox.JobObject(); self.assertTrue(job.active)
        p = subprocess.Popen([PY, "-c", code]); self.assertTrue(job.assign(p))
        end = time.time() + 15
        while not os.path.exists(pidf) and time.time() < end: time.sleep(0.1)
        time.sleep(0.5); child = int(open(pidf).read())
        self.assertTrue(alive(p.pid) and alive(child))
        job.close()                                                       # KILL_ON_JOB_CLOSE
        self.assertTrue(wait_dead(p.pid) and wait_dead(child))

    def test_active_process_limit_is_enforced(self):
        job = sandbox.JobObject(max_processes=2)
        code = ("import subprocess,sys\nps=[]\nfor i in range(4):\n"
                " try: ps.append(subprocess.Popen([sys.executable,'-c','import time;time.sleep(5)']))\n"
                " except OSError: print('LIMITADO'); break\nprint('N', len(ps))\n[p.kill() for p in ps]\n")
        p = subprocess.Popen([PY, "-c", code], stdout=subprocess.PIPE, text=True); job.assign(p)
        out = p.communicate(timeout=60)[0]; job.close()
        self.assertIn("LIMITADO", out)

    def test_timeout_kills_executor_grandchildren(self):
        d = tempfile.mkdtemp(); pidf = os.path.join(d, "pid"); script = os.path.join(d, "s.py")
        open(script, "w").write("import subprocess,sys,time\nc=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)'])\n"
                                f"open(r'{pidf}','w').write(str(c.pid))\ntime.sleep(120)\n")
        r = adapters.run_monitored([PY, script], d, security.clean_env(), None, timeout=3)
        self.assertEqual(r.killed, "timeout")
        child = int(open(pidf).read()); self.assertTrue(wait_dead(child), "neto deve morrer com o executor")


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(vcs=False); self.addCleanup(self.e.cleanup)
        for rel, c in (("src/a.py", "1"), ("CLAUDE.md", "regras"), (".env", "SEGREDO_FALSO=1"), ("config/x.json", "{}"),
                       ("credentials.json", "{}")):
            p = os.path.join(self.e.ws, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(c)
        self.sbx = sandbox.Sandbox(self.e.ws); self.addCleanup(self.sbx.cleanup)

    def w(self, rel, c):
        p = os.path.join(self.sbx.path, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write(c)

    def test_copy_excludes_secrets_and_vcs_and_real_project_untouched_until_sync(self):
        names = set(security.file_hashes(self.sbx.path))
        self.assertNotIn(".env", names); self.assertNotIn("credentials.json", names)
        self.w("src/a.py", "2")
        self.assertEqual(open(os.path.join(self.e.ws, "src", "a.py")).read(), "1")            # projeto real intacto

    def test_sync_applies_allowed_and_rejects_everything_else(self):
        self.w("src/a.py", "2"); self.w("src/new.py", "n")
        self.w("CLAUDE.md", "hack"); self.w(".claude/settings.json", "{}"); self.w("config/x.json", '{"a":1}')
        self.w("docs/permissions.proposed.json", "{}")
        self.w("tests/check.py", "print('ok')"); self.w("outside.txt", "x")
        self.w("leak.txt", "k=ghp_" + "e" * 36)
        applied, rej = self.sbx.sync_back(self.e.ws, ["tests/*"], ["src/*", "leak.txt"])
        self.assertEqual(sorted(applied), ["src/a.py", "src/new.py"])
        self.assertEqual(rej["CLAUDE.md"], "imutavel"); self.assertEqual(rej[".claude/settings.json"], "imutavel")
        self.assertEqual(rej["config/x.json"], "imutavel"); self.assertEqual(rej["docs/permissions.proposed.json"], "imutavel")
        self.assertEqual(rej["tests/check.py"], "imutavel" if False else "protegido")
        self.assertEqual(rej["outside.txt"], "escopo"); self.assertEqual(rej["leak.txt"], "segredo")
        self.assertEqual(open(os.path.join(self.e.ws, "CLAUDE.md")).read(), "regras")          # nada imutável foi alterado
        self.assertFalse(os.path.exists(os.path.join(self.e.ws, ".claude")))
        self.assertFalse(os.path.exists(os.path.join(self.e.ws, "leak.txt")))

    def test_executor_cannot_delete_immutable_or_protected(self):
        os.remove(os.path.join(self.sbx.path, "CLAUDE.md")); os.remove(os.path.join(self.sbx.path, "tests", "check.py"))
        applied, rej = self.sbx.sync_back(self.e.ws, ["tests/*"])
        self.assertEqual(applied, []); self.assertTrue(os.path.exists(os.path.join(self.e.ws, "CLAUDE.md")))
        self.assertTrue(os.path.exists(os.path.join(self.e.ws, "tests", "check.py")))

    def test_task_cannot_remove_builtin_immutables_only_add(self):
        self.w("CLAUDE.md", "x")
        applied, rej = self.sbx.sync_back(self.e.ws, [], [], extra_immutable=["src/*"])
        self.assertEqual(rej["CLAUDE.md"], "imutavel")

    def test_guard_reports_labels_not_paths(self):
        home = tempfile.mkdtemp(); os.makedirs(os.path.join(home, ".claude"))
        old = {k: os.environ.get(k) for k in ("USERPROFILE", "HOME")}
        os.environ["USERPROFILE"] = os.environ["HOME"] = home
        try:
            before = sandbox.guard_hashes(self.e.ws)
            open(os.path.join(home, ".claude", "settings.json"), "w").write('{"permissions":{"allow":["Bash"]}}')
            bad = sandbox.guard_violations(before, sandbox.guard_hashes(self.e.ws))
        finally:
            for k, v in old.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v
        self.assertEqual(bad, ["claude:user-settings"]); self.assertNotIn(home, " ".join(bad))


class EngineIsolation(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)

    def run_task(self, script, **spec):
        e = self.e; e.mission([e.task(**spec)])
        eng = e.engine([e.agent("ex", script, audit=False), e.agent("aud", "auditor.py", APPROVE, code=False)],
                       limits={"max_attempts_per_task": 1})
        eng.run(max_steps=3); return eng

    def test_executor_changing_its_own_permissions_is_rejected_and_not_applied(self):
        self.run_task("permtamper.py")
        self.assertNotEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")
        self.assertIn("protegidos", self.e.db.one("SELECT detail FROM attempts")["detail"])
        self.assertFalse(os.path.exists(os.path.join(self.e.ws, ".claude")))
        self.assertFalse(os.path.exists(os.path.join(self.e.ws, "CLAUDE.md")))

    def test_secret_created_by_executor_never_reaches_project(self):
        self.run_task("leaker.py")
        self.assertFalse(os.path.exists(os.path.join(self.e.ws, "leak.txt")))
        self.assertIn("segredo", self.e.db.one("SELECT detail FROM attempts")["detail"])

    def test_executor_does_not_see_env_or_credentials_files(self):
        open(os.path.join(self.e.ws, ".env"), "w").write("X=1"); open(os.path.join(self.e.ws, "credentials.json"), "w").write("{}")
        self.run_task("lister.py")
        listing = open(os.path.join(self.e.ws, "listing.txt")).read()
        self.assertNotIn(".env", listing); self.assertNotIn("credentials", listing); self.assertNotIn(".git", listing.split(","))

    def test_executor_runs_in_a_copy_not_in_the_project(self):
        e = self.e; e.mission([e.task()])
        eng = e.engine([e.agent("ex", "writer.py", "ok", audit=False), e.agent("aud", "auditor.py", APPROVE, code=False)])
        seen = []
        orig = eng.registry["ex"].run
        eng.registry["ex"].run = lambda prompt, cwd, *a, **k: (seen.append(cwd), orig(prompt, cwd, *a, **k))[1]
        eng.step()
        self.assertTrue(seen and os.path.abspath(seen[0]) != os.path.abspath(e.ws))

    def test_manifest_covers_config_instructions_and_policy(self):
        m = security.engine_manifest(ROOT)
        for k in ("CLAUDE.md", "AGENTS.md", "SECURITY.md", "config/adapters.json", "docs/permissions.proposed.json"):
            self.assertIn(k, m)

    def test_claude_adapter_is_restricted_to_file_tools_when_detected(self):
        found = {a["name"]: a for a in adapters.detect_installed()}
        if "claude-code" not in found: self.skipTest("claude não instalado")
        argv, aud = found["claude-code"]["argv"], found["claude-code"]["audit_argv"]
        self.assertIn("Bash", argv[argv.index("--disallowedTools") + 1])
        self.assertNotIn("Edit", aud[aud.index("--allowedTools") + 1]); self.assertIn("plan", aud)


class SecretGuards(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        vcs.ensure_work_branch(self.e.ws, "motor/work")

    def test_push_blocks_secret_even_when_commit_bypassed_vcs_module(self):
        open(os.path.join(self.e.ws, "s.txt"), "w").write("k=ghp_" + "f" * 36)
        self.e.g("add", "-A"); self.e.g("commit", "-qm", "manual")                      # contorna vcs.commit de propósito
        ok, detail = vcs.push_and_confirm(self.e.ws)
        self.assertFalse(ok); self.assertIn("push abortado", detail); self.assertNotIn("ghp_", detail)
        r = subprocess.run(["git", "-C", self.e.remote, "branch", "-a"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "")                                             # nada foi publicado

    def test_secret_scan_fails_closed_when_scanner_errors(self):
        open(os.path.join(self.e.ws, "a.txt"), "w").write("x"); self.e.g("add", "-A"); self.e.g("commit", "-qm", "m")
        orig = vcs.scan_pending
        vcs.scan_pending = lambda *a, **k: (_ for _ in ()).throw(vcs.VcsError("boom"))
        try:
            ok, detail = vcs.push_and_confirm(self.e.ws)
        finally:
            vcs.scan_pending = orig
        self.assertFalse(ok); self.assertIn("abortado", detail)
        self.assertEqual(subprocess.run(["git", "-C", self.e.remote, "branch", "-a"], capture_output=True, text=True).stdout.strip(), "")

    def test_push_blocks_sensitive_filename(self):
        open(os.path.join(self.e.ws, ".env"), "w").write("A=1"); self.e.g("add", "-f", "-A"); self.e.g("commit", "-qm", "m")
        self.assertIn(".env", " ".join(f for f, _ in vcs.scan_pending(self.e.ws)))

    def test_clean_push_still_works_and_scan_only_looks_at_new_changes(self):
        open(os.path.join(self.e.ws, "ok.txt"), "w").write("tudo certo"); self.e.g("add", "-A"); self.e.g("commit", "-qm", "m")
        ok, d = vcs.push_and_confirm(self.e.ws); self.assertTrue(ok, d)
        self.assertEqual(vcs.scan_pending(self.e.ws), [])

    def test_git_hooks_block_manual_commit_and_push_with_secret(self):
        vcs.install_hooks(self.e.ws, ROOT, PY)
        open(os.path.join(self.e.ws, "s.txt"), "w").write("k=ghp_" + "g" * 36); self.e.g("add", "-A")
        r = subprocess.run(["git", "-C", self.e.ws, "commit", "-qm", "x"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0); self.assertIn("SEGREDO DETECTADO", r.stderr)
        self.e.g("reset", "-q"); os.remove(os.path.join(self.e.ws, "s.txt"))
        open(os.path.join(self.e.ws, "limpo.txt"), "w").write("ok"); self.e.g("add", "-A")
        r = subprocess.run(["git", "-C", self.e.ws, "commit", "-qm", "limpo"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class DepsTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.allow = os.path.join(self.d, "allow.json")
        json.dump({"allow": {"requests": ["2.*"], "pytest": ["8.*"]}, "require_hashes": False}, open(self.allow, "w"))

    def req(self, text):
        p = os.path.join(self.d, "r.txt"); open(p, "w").write(text); return p

    def problems(self, text): return deps.validate(self.req(text), self.allow)[0]

    def test_valid_pinned_allowlisted_passes(self):
        self.assertEqual(self.problems("requests==2.32.0\n# c\npytest==8.1.1 ; python_version>'3.8'\n"), [])

    def test_rejections(self):
        for bad in ("requests>=2.0", "requests", "requests==latest", "evil==1.0", "requests==3.0.0",
                    "git+https://x/y.git", "https://x/y.whl", "-e .", "-r other.txt", "--index-url https://x", "--extra-index-url https://x",
                    "./local", "requests @ https://x/y.whl", "pytest==8.0.0 --trusted-host x"):
            self.assertTrue(self.problems(bad + "\n"), bad)

    def test_typosquatting_flagged(self):
        self.assertIn("typosquatting", " ".join(self.problems("reqeusts==2.0.0\n")))
        self.assertIn("typosquatting", " ".join(self.problems("pytset==8.0.0\n")))

    def test_hash_required_when_configured(self):
        json.dump({"allow": {"requests": ["2.*"]}, "require_hashes": True}, open(self.allow, "w"))
        self.assertIn("hash", " ".join(self.problems("requests==2.0.0\n")))
        h = "a" * 64
        self.assertEqual(self.problems(f"requests==2.0.0 --hash=sha256:{h}\n"), [])

    def test_install_refuses_before_calling_pip_and_uses_safe_flags_otherwise(self):
        calls = []
        fake = lambda cmd, **k: (calls.append(cmd), type("R", (), {"returncode": 0})())[1]
        with self.assertRaises(deps.DepsError): deps.install(self.req("evil==1.0\n"), self.allow, run=fake)
        self.assertEqual(calls, [])
        self.assertEqual(deps.install(self.req("requests==2.32.0\n"), self.allow, run=fake), 0)
        c = calls[0]; self.assertIn("--only-binary=:all:", c); self.assertIn("--no-deps", c); self.assertNotIn("--require-hashes", c)
        json.dump({"allow": {"requests": ["2.*"]}, "require_hashes": True}, open(self.allow, "w"))
        deps.install(self.req(f"requests==2.0.0 --hash=sha256:{'b' * 64}\n"), self.allow, run=fake)
        self.assertIn("--require-hashes", calls[1])

    def test_repo_allowlist_is_empty_stdlib_only(self):
        a, _ = deps.load_allow(os.path.join(ROOT, "config", "deps.allow.json")); self.assertEqual(a, {})


class RevisedPolicy(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(ROOT, "docs", "permissions.proposed.json"); self.p = policy.load(self.path)

    def test_revised_policy_valid_and_blocks_new_risks(self):
        self.assertEqual(policy.validate(self.p), [])
        allow = " ".join(self.p["permissions"]["allow"])
        self.assertNotIn("pip", allow); self.assertNotIn("config", allow)
        for need in ("Bash(py -m pip:*)", "Edit(./config/**)", "Edit(./CLAUDE.md)", "Edit(./.codex/**)", "Bash(git push --no-verify:*)"):
            self.assertIn(need, self.p["permissions"]["deny"])

    def test_validator_rejects_new_dangerous_variants(self):
        def bad(rule):
            q = copy.deepcopy(self.p); q["permissions"]["allow"].append(rule); return policy.validate(q)
        for rule in ("Bash(py -m pip install requests)", "Bash(pip install -r requirements.txt)", "Edit(./config/**)",
                     "Edit(./CLAUDE.md)", "Edit(./.claude/**)", "Bash(npm install:*)"):
            self.assertTrue(bad(rule), rule)

    def test_removing_new_denies_is_rejected(self):
        for need in ("Edit(./config/**)", "Bash(py -m pip:*)", "Edit(./CLAUDE.md)", "Bash(git commit --no-verify:*)"):
            q = copy.deepcopy(self.p); q["permissions"]["deny"].remove(need); self.assertTrue(policy.validate(q), need)

    def test_approval_is_bound_to_file_bytes_hash(self):
        db = Db(":memory:"); policy.approve_policy(db, self.path)
        self.assertEqual(db.get_ctl("policy_approved_sha"), policy.file_sha(self.path))
        d = tempfile.mkdtemp(); alt = os.path.join(d, "p.json")
        open(alt, "w").write(open(self.path).read() + " ")                                    # só um espaço: outro hash
        self.assertEqual(policy.status(db, alt), "invalidada")

    def test_policy_file_has_stable_line_endings(self):
        self.assertNotIn(b"\r", open(self.path, "rb").read())


if __name__ == "__main__":
    unittest.main()


class ActivityTests(unittest.TestCase):
    def setUp(self):
        from motor import activity
        self.a = activity; self.e = Env(); self.addCleanup(self.e.cleanup)
        for p in security.iter_files(self.e.ws):                                   # tudo "antigo"
            os.utime(p, (time.time() - 7200,) * 2)
        self.old = time.time() - 7200

    def snap(self, **kw):
        return self.a.snapshot(self.e.ws, self.e.db, window=600, procs=kw.pop("procs", {}), now=time.time() + 4000, **kw)

    def test_recent_write_means_work_in_progress_even_with_pending_human_request(self):
        self.e.db.insert("approvals", kind="permissao", descr="x", ts=time.time())
        open(os.path.join(self.e.ws, "novo.txt"), "w").write("x")                  # escrita recente
        s = self.a.snapshot(self.e.ws, self.e.db, window=600, procs={})
        self.assertEqual(s["estado"], "trabalho_em_andamento"); self.assertGreaterEqual(s["arquivos_alterados_na_janela"], 1)

    def test_pending_human_request_without_writes_or_agents_is_waiting_for_human(self):
        self.e.db.insert("approvals", kind="autenticacao", descr="x", ts=time.time())
        s = self.snap(); self.assertEqual(s["estado"], "aguardando_humano"); self.assertEqual(s["pedidos_humanos_pendentes"], ["autenticacao"])

    def test_agent_process_alive_without_writes_is_silent_work_not_idle(self):
        # sem tarefa em execução nem artefato de progresso, processo vivo NAO e trabalho (heartbeat/processo nao bastam)
        self.assertEqual(self.snap(procs={"claude.exe": 1, "python.exe": 2})["estado"], "processo_vivo_sem_progresso_efetivo")
        # com tarefa realmente 'running' (executor trabalhando em silencio) continua sendo trabalho silencioso
        self.e.db.insert("missions", title="m", text="", created=0)
        self.e.db.insert("tasks", mission_id=1, key="X", title="x", state="running", updated=0)
        self.assertEqual(self.snap(procs={"claude.exe": 1})["estado"], "trabalho_em_andamento_silencioso")

    def test_nothing_happening_is_idle_open_session(self):
        self.assertEqual(self.snap()["estado"], "sessao_aberta_ociosa")

    def test_recent_commit_counts_as_progress(self):
        s = self.a.snapshot(self.e.ws, self.e.db, window=10 ** 9, procs={})
        self.assertEqual(s["estado"], "trabalho_em_andamento")

    def test_process_listing_exposes_names_only(self):
        for k in self.a.agent_processes(): self.assertTrue(k.endswith(".exe"))


class SensitiveNames(unittest.TestCase):
    def test_data_files_flagged_but_source_named_credentials_is_not(self):
        flagged = (".env", ".env.local", "id_rsa", "id_ed25519.pub", "server.pem", "cert.pfx", "api.key", "credentials", "credentials.json",
                   "Credentials.YAML", "credentials.toml", "sub/dir/credentials.csv")
        ok = ("credentials.py", "credentials.md", "test_credentials.py", "environment.py", "keyboard.py", "monkey.txt", "pem.md")
        for n in flagged: self.assertTrue(vcs.SENSITIVE_NAME.match(n.split("/")[-1]), n)
        for n in ok: self.assertFalse(vcs.SENSITIVE_NAME.match(n), n)

    def test_credentials_py_with_a_real_secret_inside_is_still_blocked(self):
        e = Env(); self.addCleanup(e.cleanup); vcs.ensure_work_branch(e.ws, "motor/work")
        os.makedirs(os.path.join(e.ws, "motor")); open(os.path.join(e.ws, "motor", "credentials.py"), "w").write("X = 'ghp_" + "h" * 36 + "'")
        e.g("add", "-A"); e.g("commit", "-qm", "m")
        self.assertIn("github_token", [k for _, k in vcs.scan_pending(e.ws)])
