"""O motor nunca para calado, limpa o que criou e volta sozinho de onde estava depois de um desligamento."""
import json, os, tempfile, time, unittest
from unittest import mock

from motor import adapters, sandbox, temporarios, watchdog
from tests.helpers import Env

CONTA = "import sys\nsys.stdin.read()\nopen(sys.argv[1],'a').write('x')\nopen('out.txt','w').write('ok')\n"
USA_TEMP = "import sys,tempfile\ntempfile.mkdtemp(prefix='sobra-')\nopen(sys.argv[1],'a').write(tempfile.gettempdir()+'\\n')\n"


class Auditor(adapters.Adapter):
    """Dublê da DeepSeek: só texto, responde o que o teste mandar."""
    name, capabilities = "deepseek", {"code": False, "audit": True}

    def __init__(self, *respostas):
        self.respostas, self.chamadas = list(respostas), 0

    def available(self):
        return True

    def run(self, *a, **kw):
        self.chamadas += 1
        r = self.respostas.pop(0) if len(self.respostas) > 1 else self.respostas[0]
        return r() if callable(r) else r


BOM = adapters.Result(True, "VEREDITO: APROVADO\nok", returncode=0)
SEM_CREDITO = adapters.Result(False, "a DeepSeek recusou: HTTP 402: Insufficient Balance")


class Base(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        with open(os.path.join(self.e.scripts, "conta.py"), "w") as fh:
            fh.write(CONTA)
        self.estado = os.path.join(self.e.tmp, "estado"); os.makedirs(self.estado)
        self.vezes = os.path.join(self.e.tmp, "vezes"); self.hb = os.path.join(self.estado, "heartbeat")
        self.addCleanup(setattr, temporarios, "REGISTRO", None)
        self.e.mission([self.e.task()])

    def motor(self, *auds, **cfg):
        a = Auditor(*(auds or (BOM,)))
        eng = self.e.engine([self.e.agent("ex", "conta.py", self.vezes, audit=False), a], diario=self.estado, heartbeat=self.hb,
                            temporarias=os.path.join(self.estado, "temporarias"), **cfg)
        eng.aud = a
        return eng

    def n(self):
        return os.path.getsize(self.vezes) if os.path.exists(self.vezes) else 0

    def diario(self):
        try:
            with open(os.path.join(self.estado, "diario.jsonl"), encoding="utf-8") as fh:
                return [json.loads(x)["texto"] for x in fh]
        except OSError:
            return []

    def ctl(self, k):
        return json.loads(self.e.db.get_ctl(k) or "{}")

    def tarefa(self):
        return self.e.db.one("SELECT * FROM tasks")


class Avisos(Base):
    def test_fila_vazia_pausa_e_emergencia_dizem_o_motivo(self):
        eng = self.motor()
        for _ in range(3):
            eng.step()
        self.assertIn("fila", self.ctl("parado")["por"])
        for chave, palavra in (("paused", "pausa"), ("emergency", "emergência")):
            self.e.db.set_ctl(chave, "1"); eng.step(); self.e.db.set_ctl(chave, "0")
            self.assertIn(palavra, self.ctl("parado")["por"]); self.assertTrue(self.ctl("parado")["voltar"])
            self.assertTrue(any(x.startswith("Parado por: ") and palavra in x for x in self.diario()))

    def test_parada_curta_entre_tarefas_nao_enche_o_diario_mas_a_longa_entra(self):
        eng = self.motor()
        for _ in range(4):
            eng.step()
        self.assertFalse([x for x in self.diario() if x.startswith("Parado")])
        with mock.patch("motor.avisos.time.time", return_value=time.time() + 90):
            eng.step(); eng.step()
        self.assertEqual(len([x for x in self.diario() if x.startswith("Parado")]), 1)

    def test_auditor_sem_credito_avisa_na_hora_com_o_erro_exato_e_volta_sozinho(self):
        eng = self.motor(SEM_CREDITO, BOM)
        eng.step()
        aviso = [x for x in self.diario() if "HTTP 402: Insufficient Balance" in x]
        self.assertEqual(len(aviso), 1); self.assertIn("HTTP 402", self.ctl("auditor_erro")["erro"])
        eng.step()
        self.assertIn("auditor", self.ctl("parado")["por"].lower()); self.assertIn("HTTP 402", self.ctl("parado")["por"])
        self.assertEqual(eng.aud.chamadas, 1)                      # espera, não insiste a cada ciclo
        self.e.db.set_ctl("unavail:deepseek", "0"); self.e.db.set_ctl(f"audit_after:{self.tarefa()['id']}", "0")
        eng.step()
        self.assertEqual(self.tarefa()["state"], "done"); self.assertEqual(self.n(), 1)
        self.assertEqual(self.ctl("auditor_erro"), {}); self.assertTrue(any("voltou a responder" in x for x in self.diario()))


class Guarda(Base):
    def test_guarda_avisa_uma_vez_quando_o_motor_nao_pode_ligar(self):
        from motor import guard
        g = guard.Guard(["x"], self.e.ws, state_dir=self.estado)
        for r in ("release_invalida", "release_invalida", "ok", "release_invalida"):
            g.avisar(r)
        self.assertEqual(sum(x.startswith("Parado por: nenhuma versão") for x in self.diario()), 2)


class Limpeza(Base):
    def test_depois_da_tarefa_nao_sobra_pasta_temporaria(self):
        with open(os.path.join(self.e.scripts, "usa.py"), "w") as fh:
            fh.write(USA_TEMP)
        visto = os.path.join(self.e.tmp, "visto"); import sys
        self.e.db.exec("UPDATE tasks SET spec=?", (json.dumps({"test_cmd": f'"{sys.executable}" "{self.e.scripts}/usa.py" "{visto}"'}),))
        eng = self.motor(); eng.step()
        self.assertEqual(self.tarefa()["state"], "done")
        usada = open(visto).read().strip()
        self.assertNotEqual(os.path.normcase(usada), os.path.normcase(tempfile.gettempdir())); self.assertFalse(os.path.exists(usada))
        self.assertEqual(os.listdir(os.path.join(self.estado, "temporarias")), [])

    def test_sobra_de_motor_que_morreu_e_apagada_e_pasta_alheia_nunca(self):
        self.motor()
        sobra, alheia, viva = (tempfile.mkdtemp(prefix=p) for p in ("motor-sbx-", "motor-sbx-", "motor-sbx-"))
        self.addCleanup(os.rmdir, alheia); self.addCleanup(os.rmdir, viva)
        reg = os.path.join(self.estado, "temporarias"); os.makedirs(reg, exist_ok=True)
        for p, pid in ((sobra, 999999), (self.e.ws, 999999), (viva, os.getppid())):
            with open(os.path.join(reg, os.path.basename(p) + ".json"), "w") as fh:
                json.dump({"pasta": p, "pid": pid, "nasceu": sandbox.proc_ctime(pid)}, fh)
        temporarios.limpar()
        self.assertFalse(os.path.exists(sobra))
        for p in (alheia, self.e.ws, viva):        # sem registro; fora da pasta temporária; dono ainda rodando
            self.assertTrue(os.path.isdir(p))


class Desligamento(Base):
    """O PC desligou: o último sinal de vida é anterior à hora em que o computador ligou."""
    def cair(self, eng, onde):
        with mock.patch.object(type(eng), onde, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            eng.step()
        self.assertEqual(self.tarefa()["state"], "running")

    def religar(self, *auds):
        ontem = time.time() - 3600
        os.utime(self.hb, (ontem, ontem)); self.e.db.exec("UPDATE tasks SET updated=?, lease_expires=?", (ontem, time.time() + 900))
        with mock.patch("motor.sandbox.ligou_em", return_value=time.time() - 60):
            eng = self.motor(*auds); eng.step()
        return eng, time.strftime("%H:%M", time.localtime(ontem))

    def test_testes_interrompidos_continuam_sem_chamar_a_ia_de_novo_nem_perder_tentativa(self):
        self.cair(self.motor(), "_run_tests"); self.assertEqual(self.n(), 1)
        meia = os.path.join(self.e.ws, ".motor-sync-abc"); open(meia, "w").close()
        _, hora = self.religar()
        self.assertFalse(os.path.exists(meia))
        self.assertEqual((self.n(), self.tarefa()["state"], self.tarefa()["attempts"]), (1, "done", 1))
        self.assertIn(self.e.db.get_ctl(f"recov:{self.tarefa()['id']}"), (None, "0"))
        self.assertTrue(any(x.startswith(f"Voltou após desligamento às {hora}") for x in self.diario()), self.diario())
        self.assertEqual(self.ctl("voltou")["caiu"], hora)

    def test_codigo_mudado_depois_da_queda_nao_e_aproveitado(self):
        self.cair(self.motor(), "_run_tests")
        with open(os.path.join(self.e.ws, "out.txt"), "w") as fh:
            fh.write("outro")
        self.religar()
        self.assertEqual(self.n(), 2)

    def test_desligamentos_seguidos_nunca_travam_a_tarefa(self):
        tid = self.tarefa()["id"]
        for _ in range(5):
            ontem = time.time() - 3600
            self.e.db.exec("UPDATE tasks SET state='running', lease_owner='x:1:a', lease_expires=?, updated=?", (time.time() + 900, ontem))
            self.assertEqual(watchdog.recover(self.e.db, desligou=time.time() - 60), [tid])
            self.assertEqual(self.tarefa()["state"], "ready")

    def test_reiniciar_so_o_motor_nao_e_desligamento(self):
        self.motor().step()
        with mock.patch("motor.sandbox.ligou_em", return_value=time.time() - 86400):
            self.motor().step()
        self.assertFalse([x for x in self.diario() if x.startswith("Voltou após")])

    def test_hora_em_que_ligou_e_plausivel(self):
        t = sandbox.ligou_em()
        self.assertTrue(t is None or 0 < t <= time.time() + 1)


if __name__ == "__main__":
    unittest.main()
