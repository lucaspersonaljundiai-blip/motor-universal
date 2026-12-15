"""Ocorrencia 175: depois de reiniciar o computador, o numero (pid) da guarda antiga pode ir para outro programa.
Isso nao pode impedir a guarda nova de subir; uma guarda viva de verdade continua barrando a segunda."""
import os, subprocess, sys, tempfile, time, unittest
from unittest import mock

from motor import guard


class GuardReusedPidTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.g = guard.Guard([sys.executable, "-c", "pass"], t.name, state_dir=t.name)
        self.other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])   # programa qualquer
        self.addCleanup(self.other.wait); self.addCleanup(self.other.kill)

    def lock(self, text, age=0):
        with open(self.g.lock_path, "w") as fh:
            fh.write(text)
        os.utime(self.g.lock_path, (time.time() - age,) * 2)

    def log(self):
        with open(self.g.log_path, encoding="utf-8") as fh:
            return fh.read()

    def holder(self):
        with open(self.g.lock_path) as fh:
            return int(fh.read().split()[0])

    @unittest.skipUnless(os.name == "nt", "horario de criacao pelo Windows")
    def test_old_lock_whose_pid_now_belongs_to_a_newer_program_is_taken_over(self):
        self.lock(str(self.other.pid), age=3600)             # formato antigo, gravado antes de o programa existir
        self.g.acquire()
        self.assertEqual(self.holder(), os.getpid())
        self.assertIn("lock_obsoleto", self.log())

    def test_new_lock_with_same_pid_but_another_process_is_taken_over(self):
        self.g.acquire()
        mark = open(self.g.lock_path).read().split()[1]      # identidade de ESTE processo, nao do outro
        self.lock(f"{self.other.pid} {mark}")
        self.g.acquire()
        self.assertEqual(self.holder(), os.getpid())

    def test_live_guard_still_blocks_the_second_and_the_refusal_is_logged_once(self):
        for text in (str(self.other.pid), f"{self.other.pid} {guard.process_mark(self.other.pid)}"):
            time.sleep(0.1)
            self.lock(text)
            for _ in range(3):
                with self.assertRaises(guard.AlreadyRunning):
                    self.g.acquire()
            self.assertEqual(self.holder(), self.other.pid)
        self.assertEqual(self.log().count("guarda_duplicada"), 1)

    def test_unreadable_holder_blocks_unless_the_lock_is_older_than_the_boot(self):
        with mock.patch.object(guard, "process_mark", return_value=guard.UNKNOWN):
            self.lock(f"{self.other.pid} 123")
            with mock.patch.object(guard, "boot_time", return_value=time.time() - 3600):
                with self.assertRaises(guard.AlreadyRunning):
                    self.g.acquire()                         # na duvida, nunca duas guardas
            with mock.patch.object(guard, "boot_time", return_value=time.time() + 3600):
                self.g.acquire()
        self.assertEqual(self.holder(), os.getpid())

    def test_finished_process_is_not_alive_even_with_an_open_handle(self):
        self.other.kill(); self.other.wait()
        self.assertFalse(guard.pid_alive(self.other.pid))
        self.assertTrue(guard.pid_alive(os.getpid()))


if __name__ == "__main__":
    unittest.main()
