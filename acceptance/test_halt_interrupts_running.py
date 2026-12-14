"""Ocorrência 30 (auditoria final 13/12, achado 8): pausa/emergência acionada DURANTE os testes ou a auditoria precisa
interromper o processo que está rodando (não esperar ele acabar) e não pode deixar commit local nem push."""
import os, subprocess, threading, time, unittest

from tests.helpers import Env, PY

LENTO = 40   # segundos que o teste/auditor demoraria se ninguém o interrompesse


class HaltInterruptsRunningTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        self.marca = os.path.join(self.e.tmp, "lento")         # existe = o processo demora LENTO s
        open(self.marca, "w").close()
        lento = os.path.join(self.e.scripts, "lento.py")
        open(lento, "w").write(
            "import os,sys,time\nm=sys.argv[1]\nif os.path.exists(m):\n    time.sleep(%d)\n"
            "if len(sys.argv)>2:\n    sys.stdin.read(); print(sys.argv[2])\nelse:\n"
            "    sys.exit(0 if open('out.txt').read().strip()=='ok' else 1)\n" % LENTO)
        self.lento = lento

    def commits(self):
        return int(self.e.g("rev-list", "--all", "--count"))

    def published(self):
        return subprocess.run(["git", "-C", self.e.remote, "for-each-ref"], capture_output=True, text=True).stdout.strip()

    def acionar(self, chave):
        threading.Timer(2.0, lambda: self.e.db.set_ctl(chave, "1")).start()

    def conferir(self, chave, inicio):
        gasto = time.time() - inicio
        self.assertLess(gasto, LENTO / 2, f"o motor esperou o processo acabar ({gasto:.0f} s) em vez de interrompê-lo")
        self.assertEqual(self.published(), "", "houve push depois da parada")
        self.assertEqual(self.commits(), 1, "houve commit local depois da parada")
        self.assertNotEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")
        os.remove(self.marca)
        self.e.db.set_ctl(chave, "0")                          # liberado pelo Lucas: segue normalmente
        for _ in range(4):
            if self.eng.step() == "concluida":
                break
        self.assertEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")

    def test_emergency_interrupts_running_tests(self):
        aud = self.e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)
        self.eng = self.e.engine([self.e.agent("w", "writer.py", "ok", audit=False), aud])
        self.e.mission([self.e.task("A", test_cmd=f'"{PY}" "{self.lento}" "{self.marca}"')])
        self.acionar("emergency")
        inicio = time.time()
        self.eng.step()
        self.conferir("emergency", inicio)

    def test_pause_interrupts_running_audit(self):
        aud = self.e.agent("a", "lento.py", self.marca, "VEREDITO: APROVADO", code=False)
        self.eng = self.e.engine([self.e.agent("w", "writer.py", "ok", audit=False), aud])
        self.e.mission([self.e.task("A")])
        self.acionar("paused")
        inicio = time.time()
        self.eng.step()
        self.conferir("paused", inicio)


if __name__ == "__main__":
    unittest.main()
