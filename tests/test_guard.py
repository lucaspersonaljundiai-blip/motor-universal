import os, subprocess, sys, tempfile, time, unittest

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
        d = tempfile.mkdtemp(); out, cmds = guard.write_task_xml("C:/proj", os.path.join(d, "t.xml"))
        self.assertTrue(os.path.exists(out))
        self.assertTrue(cmds["instalar"].startswith("schtasks /Create")); self.assertIn("/Delete", cmds["remover"])
        r = subprocess.run(["schtasks", "/Query", "/TN", guard.TASK_NAME], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, "o teste nunca deve instalar a tarefa")
