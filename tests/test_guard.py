import os, subprocess, sys, tempfile, time, unittest
from unittest import mock

from motor import guard
from motor.db import Db
from tests.helpers import PY

SLEEPER = "import time\nwhile True: time.sleep(1)\n"


def mk(tmp, script_text=SLEEPER, **kw):
    script = os.path.join(tmp, "d.py"); open(script, "w").write(script_text)
    return guard.Guard([PY, script], tmp, state_dir=os.path.join(tmp, "st"), db_path=os.path.join(tmp, "st", "m.db"), **kw)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.g = mk(self.tmp)
        self.addCleanup(lambda: self.g.stop_daemon("teste"))

    def test_starts_once_and_never_duplicates(self):
        self.assertEqual(self.g.run_once(), "iniciado"); pid = self.g.proc.pid
        for _ in range(3):
            self.g.hb = None; open(self.g.heartbeat, "w").write("x")          # heartbeat fresco
            self.assertEqual(self.g.run_once(), "ok")
        self.assertEqual(self.g.proc.pid, pid)

    def test_single_instance_lock_and_stale_lock_takeover(self):
        holder = subprocess.Popen([PY, "-c", "import sys,time\nfrom motor import guard\n"
                                   f"g=guard.Guard(['x'], r'{self.tmp}', state_dir=r'{self.tmp}/st')\ng.acquire()\nprint('ok',flush=True)\ntime.sleep(60)\n"],
                                  cwd=guard.ROOT, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: subprocess.run(["taskkill", "/PID", str(holder.pid), "/F"], capture_output=True))
        self.assertEqual(holder.stdout.readline().strip(), "ok")
        with self.assertRaises(guard.AlreadyRunning): self.g.acquire()                   # outro processo detém o lock
        subprocess.run(["taskkill", "/PID", str(holder.pid), "/F"], capture_output=True); holder.wait(timeout=10)
        self.g.acquire(); self.g.release()                                                # detentor morreu: lock é retomado
        open(self.g.lock_path, "w").write("999999")                            # lock de processo morto
        self.g.acquire(); self.assertIn("lock_obsoleto", open(self.g.log_path).read()); self.g.release()

    def test_recovers_after_daemon_crash_and_logs_it(self):
        self.g.run_once(); pid = self.g.proc.pid
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True); self.g.proc.wait(timeout=10)
        self.assertEqual(self.g.run_once(), "recuperado"); self.assertNotEqual(self.g.proc.pid, pid)
        log = open(self.g.log_path).read(); self.assertIn("daemon_morreu", log); self.assertIn("recuperacao_queda", log)

    def test_hung_daemon_without_heartbeat_is_killed_and_replaced(self):
        g = mk(self.tmp, hb_timeout=1); self.addCleanup(lambda: g.stop_daemon("t"))
        g.run_once(); pid = g.proc.pid; time.sleep(2.2)
        self.assertEqual(g.run_once(), "recuperado"); self.assertNotEqual(g.proc.pid, pid)
        self.assertIn("heartbeat_obsoleto", open(g.log_path).read())
        end = time.time() + 10
        while guard.pid_alive(pid) and time.time() < end: time.sleep(0.2)
        self.assertFalse(guard.pid_alive(pid))

    def test_manual_pause_and_emergency_prevent_start_and_are_never_cleared(self):
        db = Db(self.g.db_path); db.set_ctl("paused", "1")
        self.assertEqual(self.g.run_once(), "pausado"); self.assertIsNone(self.g.proc)
        self.assertEqual(Db(self.g.db_path).get_ctl("paused"), "1")
        db.set_ctl("paused", "0"); db.set_ctl("emergency", "1")
        self.assertEqual(self.g.run_once(), "emergencia"); self.assertIsNone(self.g.proc)
        self.assertEqual(db.get_ctl("emergency"), "1"); self.assertIn("nao_inicia", open(self.g.log_path).read())

    def test_pause_during_run_does_not_restart_after_crash(self):
        self.g.run_once(); pid = self.g.proc.pid
        Db(self.g.db_path).set_ctl("paused", "1")
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True); self.g.proc.wait(timeout=10)
        self.assertEqual(self.g.run_once(), "pausado"); self.assertIsNone(self.g.proc)

    @unittest.skipUnless(os.name == "nt", "Job Object")
    def test_daemon_dies_if_guard_dies(self):
        code = ("import sys\nfrom motor import guard\nimport tempfile\n"
                f"g=guard.Guard([sys.executable,'-c','import time;time.sleep(300)'], r'{self.tmp}', state_dir=r'{self.tmp}/st2')\n"
                "g.run_once(); print(g.proc.pid, flush=True)\nimport time; time.sleep(300)\n")
        p = subprocess.Popen([PY, "-c", code], cwd=guard.ROOT, stdout=subprocess.PIPE, text=True)
        dpid = int(p.stdout.readline()); self.assertTrue(guard.pid_alive(dpid))
        subprocess.run(["taskkill", "/PID", str(p.pid), "/F"], capture_output=True)
        end = time.time() + 10
        while guard.pid_alive(dpid) and time.time() < end: time.sleep(0.2)
        self.assertFalse(guard.pid_alive(dpid), "daemon não pode sobreviver à guarda (evita duplicidade)")


if __name__ == "__main__":
    unittest.main()


class PostgresHaltTests(unittest.TestCase):
    """Com MOTOR_DSN não existe arquivo SQLite: a guarda precisa consultar o banco e falhar fechada."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.g = mk(self.tmp)
        self.addCleanup(lambda: self.g.stop_daemon("teste"))
        self.server = os.path.join(self.tmp, "servidor.db")          # faz o papel do servidor PostgreSQL
        for p in (mock.patch.dict(os.environ, {"MOTOR_DSN": "postgresql://teste"}),
                  mock.patch.object(guard, "Db", lambda path: self.open_server())):
            p.start(); self.addCleanup(p.stop)

    def open_server(self):
        with mock.patch.dict(os.environ, {"MOTOR_DSN": ""}):
            return Db(self.server)

    def ctl(self, key, value):
        db = self.open_server(); db.set_ctl(key, value); db.close()

    def test_pause_and_emergency_are_read_without_local_file(self):
        self.assertFalse(os.path.exists(self.g.db_path))
        self.ctl("paused", "1")
        self.assertEqual(self.g.run_once(), "pausado"); self.assertIsNone(self.g.proc)
        self.ctl("paused", "0"); self.ctl("emergency", "1")
        self.assertEqual(self.g.run_once(), "emergencia"); self.assertIsNone(self.g.proc)

    def test_unreachable_database_never_starts_or_recovers_and_does_not_log_the_dsn(self):
        def down(path):
            raise OSError("detalhe-privado-do-servidor")
        with mock.patch.object(guard, "Db", down):
            self.assertEqual(self.g.run_once(), "banco_inacessivel"); self.assertIsNone(self.g.proc)
        log = open(self.g.log_path).read()
        self.assertIn("controle_ilegivel erro=OSError", log); self.assertNotIn("detalhe-privado", log)
        self.assertEqual(self.g.run_once(), "iniciado")               # banco de volta: retoma sozinho
        subprocess.run(["taskkill", "/PID", str(self.g.proc.pid), "/F"], capture_output=True); self.g.proc.wait(timeout=10)
        with mock.patch.object(guard, "Db", down):
            self.assertEqual(self.g.run_once(), "banco_inacessivel"); self.assertIsNone(self.g.proc)


class TaskDefinition(unittest.TestCase):
    def test_xml_is_wellformed_least_privilege_single_instance_no_secrets_and_not_installed(self):
        import re, xml.dom.minidom
        x = guard.render_task_xml("PC" + chr(92) + "user", r"C:/py/python.exe", r"C:/motor", r"C:/proj")
        xml.dom.minidom.parseString(x.split("?>", 1)[1].encode("utf-8"))
        for need in ("<RunLevel>LeastPrivilege</RunLevel>", "<LogonType>InteractiveToken</LogonType>",
                     "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>", "<Interval>PT1M</Interval>",
                     "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", "<RestartOnFailure>", "<LogonTrigger>", "-m motor.guard"):
            self.assertIn(need, x)
        self.assertNotIn("HighestAvailable", x); self.assertNotIn("<Password>", x)
        self.assertFalse(re.search(r"(?i)token|api[_-]?key|secret", x.replace("InteractiveToken", "")))   # valor legítimo do agendador
        from motor import security
        self.assertEqual(security.scan_text(x), [])

    def test_write_task_xml_only_writes_a_file_and_prints_commands(self):
        q = lambda: subprocess.run(["schtasks", "/Query", "/TN", guard.TASK_NAME], capture_output=True, text=True).returncode
        antes = q()                                                      # a tarefa pode já ter sido instalada pelo Lucas
        d = tempfile.mkdtemp(); out, cmds = guard.write_task_xml("C:/proj", os.path.join(d, "t.xml"))
        self.assertTrue(os.path.exists(out))
        self.assertTrue(cmds["instalar"].startswith("schtasks /Create")); self.assertIn("/Delete", cmds["remover"])
        self.assertEqual(q(), antes, "gerar o XML nunca deve instalar nem remover a tarefa")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        from motor import release
        self.rel = release
        self.repo = tempfile.mkdtemp(); self.st = tempfile.mkdtemp()
        g = lambda *a: subprocess.run(["git", "-C", self.repo, *a], capture_output=True, check=True)
        g("init", "-q"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        os.makedirs(os.path.join(self.repo, "motor")); open(os.path.join(self.repo, "motor", "a.py"), "w").write("V=1\n")
        g("add", "-A"); g("commit", "-qm", "c1"); self.g = g

    def test_release_contains_only_committed_content(self):
        open(os.path.join(self.repo, "motor", "a.py"), "w").write("V=2 # nao commitado\n")
        open(os.path.join(self.repo, "novo.py"), "w").write("x")
        short, path = self.rel.create(self.repo, self.st)
        self.assertEqual(open(os.path.join(path, "motor", "a.py")).read(), "V=1\n")
        self.assertFalse(os.path.exists(os.path.join(path, "novo.py")))
        self.assertEqual(self.rel.current(self.st), (short, path))

    def test_new_commit_gives_new_release_and_old_stays(self):
        s1, p1 = self.rel.create(self.repo, self.st)
        open(os.path.join(self.repo, "motor", "a.py"), "w").write("V=3\n"); self.g("commit", "-qam", "c2")
        s2, p2 = self.rel.create(self.repo, self.st)
        self.assertNotEqual(s1, s2); self.assertTrue(os.path.isdir(p1)); self.assertEqual(self.rel.current(self.st)[0], s2)

    def test_no_release_means_none(self):
        self.assertEqual(self.rel.current(self.st), (None, None))

    def test_guard_env_uses_release_and_swaps_daemon_on_new_version(self):
        s1, p1 = self.rel.create(self.repo, self.st)
        tmp = tempfile.mkdtemp(); script = os.path.join(tmp, "d.py"); open(script, "w").write(SLEEPER)
        g = guard.Guard([PY, script], tmp, state_dir=self.st, db_path=os.path.join(self.st, "m.db"))
        self.addCleanup(lambda: g.stop_daemon("teste"))
        self.assertEqual(g.run_once(), "iniciado"); self.assertEqual(g.release_id, s1)
        self.assertTrue(g.build_env()["PYTHONPATH"].startswith(p1))
        old = g.proc.pid
        open(os.path.join(self.repo, "motor", "a.py"), "w").write("V=4\n"); self.g("commit", "-qam", "c3")
        s2, _ = self.rel.create(self.repo, self.st)
        open(g.heartbeat, "w").write("x")
        self.assertEqual(g.run_once(), "atualizado"); self.assertNotEqual(g.proc.pid, old); self.assertEqual(g.release_id, s2)
        self.assertIn("nova_versao", open(g.log_path).read())

    def test_daemon_runs_with_release_as_cwd_not_working_tree(self):
        s1, p1 = self.rel.create(self.repo, self.st)
        tmp = tempfile.mkdtemp(); out = os.path.join(tmp, "cwd.txt")
        code = f"import os,time;open(r'{out}','w').write(os.getcwd());time.sleep(30)"
        g = guard.Guard([PY, "-c", code], tmp, state_dir=self.st, db_path=os.path.join(self.st, "m.db"))
        self.addCleanup(lambda: g.stop_daemon("teste"))
        g.run_once(); time.sleep(1.5)
        self.assertEqual(os.path.normcase(open(out).read()), os.path.normcase(p1))

    def test_default_command_isolates_cwd_from_sys_path(self):
        self.assertIn("-P", guard.default_command("C:/x"))


class ControlledUpdate(unittest.TestCase):
    def setUp(self):
        from motor import release
        self.rel = release
        self.repo = tempfile.mkdtemp(); self.st = tempfile.mkdtemp()
        self.git = lambda *a: subprocess.run(["git", "-C", self.repo, *a], capture_output=True, check=True)
        self.git("init", "-q"); self.git("config", "user.email", "t@t"); self.git("config", "user.name", "t")
        os.makedirs(os.path.join(self.repo, "motor")); self.f = os.path.join(self.repo, "motor", "a.py")
        open(self.f, "w").write("V=1\n"); self.git("add", "-A"); self.git("commit", "-qm", "c1")

    def commit(self, v):
        open(self.f, "w").write(f"V={v}\n"); self.git("commit", "-qam", f"c{v}")
        return self.rel.create(self.repo, self.st)

    def test_fresh_release_verifies_and_pycache_is_ignored(self):
        s, p = self.rel.create(self.repo, self.st)
        os.makedirs(os.path.join(p, "motor", "__pycache__")); open(os.path.join(p, "motor", "__pycache__", "a.pyc"), "w").write("x")
        self.assertEqual(self.rel.verify(self.st, s), [])

    def test_modified_missing_extra_and_forged_manifest_are_detected(self):
        s, p = self.rel.create(self.repo, self.st); a = os.path.join(p, "motor", "a.py")
        open(a, "w").write("V=999\n"); self.assertTrue(any(x.startswith("alterado:") for x in self.rel.verify(self.st, s)))
        os.remove(a); self.assertTrue(any(x.startswith("ausente:") for x in self.rel.verify(self.st, s)))
        open(a, "w").write("V=1\n"); open(os.path.join(p, "evil.py"), "w").write("x")
        self.assertTrue(any(x.startswith("extra:") for x in self.rel.verify(self.st, s)))
        os.remove(os.path.join(p, "evil.py"))
        open(a, "w").write("V=7\n")                                            # adulterar arquivo E reescrever o manifesto da pasta
        import json
        m = os.path.join(p, "MANIFEST.json"); d = json.load(open(m)); d["motor/a.py"] = self.rel._sha(a); json.dump(d, open(m, "w"), sort_keys=True)
        self.assertIn("manifesto_adulterado", self.rel.verify(self.st, s))     # o selo fora da pasta denuncia

    def test_update_keeps_previous_and_rollback_restores_it_marking_bad(self):
        s1, _ = self.rel.create(self.repo, self.st); s2, _ = self.commit(2)
        self.assertEqual(self.rel._read(self.st, "PREVIOUS"), s1)
        self.assertEqual(self.rel.rollback(self.st)[0], s1)
        self.assertTrue(self.rel.is_bad(self.st, s2)); self.assertEqual(self.rel.current(self.st)[0], s1)

    def test_rollback_without_valid_previous_returns_none(self):
        self.rel.create(self.repo, self.st); self.assertEqual(self.rel.rollback(self.st), (None, None))

    def _guard(self):
        tmp = tempfile.mkdtemp(); sc = os.path.join(tmp, "d.py"); open(sc, "w").write(SLEEPER)
        g = guard.Guard([PY, sc], tmp, state_dir=self.st, db_path=os.path.join(self.st, "m.db"))
        self.addCleanup(lambda: g.stop_daemon("teste")); return g

    def test_guard_refuses_tampered_release_and_rolls_back(self):
        s1, _ = self.rel.create(self.repo, self.st); s2, p2 = self.commit(2)
        open(os.path.join(p2, "motor", "a.py"), "w").write("V=evil\n")
        g = self._guard(); self.assertEqual(g.run_once(), "iniciado")
        self.assertEqual(g.release_id, s1); log = open(g.log_path).read()
        self.assertIn("release_reprovada", log); self.assertIn("rollback", log)

    def test_guard_does_not_run_when_tampered_and_no_rollback(self):
        s1, p1 = self.rel.create(self.repo, self.st); open(os.path.join(p1, "motor", "a.py"), "w").write("V=evil\n")
        g = self._guard(); self.assertEqual(g.run_once(), "release_invalida"); self.assertIsNone(g.proc)
        self.assertIn("rollback_indisponivel", open(g.log_path).read())

    def test_failed_update_reverts_automatically(self):
        s1, _ = self.rel.create(self.repo, self.st)
        tmp = tempfile.mkdtemp(); sc = os.path.join(tmp, "d.py")
        open(sc, "w").write("import os,sys,time\nif 'releases' in os.getcwd() and os.path.basename(os.getcwd())!='%s': sys.exit(3)\nwhile True: time.sleep(1)\n" % s1)
        g = guard.Guard([PY, sc], tmp, state_dir=self.st, db_path=os.path.join(self.st, "m.db"))
        self.addCleanup(lambda: g.stop_daemon("teste"))
        self.assertEqual(g.run_once(), "iniciado"); open(g.heartbeat, "w").write("x")
        s2, _ = self.commit(2)
        self.assertEqual(g.run_once(), "atualizado"); g.proc.wait(timeout=10)       # a nova versão morre ao iniciar
        g.run_once()
        self.assertEqual(self.rel.current(self.st)[0], s1); self.assertTrue(self.rel.is_bad(self.st, s2))
        self.assertIn("atualizacao_falhou", open(g.log_path).read())
