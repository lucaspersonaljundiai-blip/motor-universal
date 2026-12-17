"""Publicação automática: sai sozinha só com tudo certo; arquivo sensível espera o Lucas; versão ruim volta sozinha."""
import json, os, subprocess, time, unittest

from motor import guard, issues, release
from tests.helpers import PY, Env

SLEEPER = "import time\nwhile True: time.sleep(1)\n"
OK = "VEREDITO: APROVADO\nrequisito atendido"


class Publicacao(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        e = self.e
        os.makedirs(os.path.join(e.ws, "motor"))
        self.grava("motor/a.py", "V = 1\n"); self.grava("motor/guard.py", "G = 1\n"); self.grava(".gitignore", "state/\n")
        e.g("add", "-A"); e.g("commit", "-qm", "motor")
        self.st = os.path.join(e.ws, "state"); os.makedirs(self.st)
        self.base, _ = release.create(e.ws, self.st)
        self.politica(testes=[f'"{PY}" -c "print(1)"'], fumaca=[f'"{PY}" -c "print(1)"'])

    def grava(self, rel, texto):
        with open(os.path.join(self.e.ws, rel), "w", encoding="utf-8") as fh:
            fh.write(texto)

    def politica(self, **kw):
        self.pol = {"ligado": True, "intervalo_horas": 6, "sensiveis": ["motor/guard.py", "config/*"], "funcoes": {"motor/a.py": ["limite*"]},
                    "palavras": ["MOTOR_CFG", r"\bnexus\b"], "testes": [], "fumaca": [], **getattr(self, "pol", {}), **kw}
        self.arq = os.path.join(self.e.tmp, "publicacao.json")
        with open(self.arq, "w", encoding="utf-8") as fh:
            json.dump(self.pol, fh)

    def motor(self, *escritas):
        ex = self.e.agent("ex", "filewriter.py", *(escritas or ("out.txt=ok",)), audit=False)
        return self.e.engine([ex, self.e.agent("aud", "auditor.py", OK, code=False)],
                             publicacao={"estado": self.st, "politica": self.arq})

    def rodar(self, eng, n=8):
        return [eng.step() for _ in range(n)]

    def atual(self):
        return release.current(self.st)[0]

    def cabeca(self):
        return self.e.g("rev-parse", "motor/work")[:12]

    def diario(self):
        try:
            return open(os.path.join(self.st, "diario.jsonl"), encoding="utf-8").read()
        except OSError:
            return ""

    def guarda(self):
        s = os.path.join(self.e.tmp, "d.py")
        with open(s, "w") as fh:
            fh.write(SLEEPER)
        g = guard.Guard([PY, s], self.e.ws, state_dir=self.st, db_path=os.path.join(self.e.tmp, "m.db"))
        self.addCleanup(lambda: g.stop_daemon("teste"))
        return g

    # ---- publica
    def test_publica_sozinho_quando_tudo_passa(self):
        self.e.mission([self.e.task()])
        self.assertIn("publicada", self.rodar(self.motor()))
        self.assertEqual((self.atual(), release._read(self.st, "PREVIOUS")), (self.cabeca(), self.base))
        ev = self.e.db.one("SELECT data FROM events WHERE kind='publicacao'")["data"]
        self.assertIn("T1", ev); self.assertIn(self.cabeca(), ev)
        self.assertIn("T1", self.diario()); self.assertIn("out.txt", self.diario())
        self.assertFalse(self.e.db.rows("SELECT id FROM approvals"))

    def test_teto_do_dia_batido_tambem_segura_a_publicacao(self):
        self.e.mission([self.e.task()])
        eng = self.motor(); eng.step()                                    # tarefa pronta: o próximo passo publicaria
        eng.budget.record(None, "x", 50, 0)
        eng.budget.limits.update(max_cost=1000, max_cost_day=10)
        self.assertNotIn("publicada", self.rodar(eng, 3)); self.assertEqual(self.atual(), self.base)
        self.e.db.exec("UPDATE usage SET ts=ts-86400")                    # meia-noite: volta sozinho
        self.assertIn("publicada", self.rodar(eng, 3)); self.assertEqual(self.atual(), self.cabeca())

    def test_teste_falhando_nao_publica(self):
        self.politica(testes=[f'"{PY}" -c "raise SystemExit(1)"'])
        self.e.mission([self.e.task()])
        self.assertNotIn("publicada", self.rodar(self.motor()))
        self.assertEqual(self.atual(), self.base)
        self.assertTrue(self.e.db.rows("SELECT id FROM issues WHERE fingerprint LIKE 'publicacao-testes-%'"))

    def feitas(self, *tarefas):
        """Roda cada tarefa (nome, escritas) até o fim, uma por vez, sem publicar: dá commits separados e todos aprovados."""
        for nome, escritas in tarefas:
            self.e.mission([self.e.task(nome, test_cmd=f'"{PY}" -c "pass"')])
            eng = self.motor(*escritas); eng.cfg.pop("publicacao"); self.rodar(eng, 8)
            self.assertEqual(self.e.db.one("SELECT state FROM tasks WHERE key=?", (nome,))["state"], "done")

    def test_arquivo_sensivel_fica_de_fora_sem_pedir_nada_ao_lucas(self):
        self.e.mission([self.e.task()])
        eng = self.motor("out.txt=ok", "motor/guard.py=G = 2")
        self.assertNotIn("publicada", self.rodar(eng))
        self.assertEqual(self.atual(), self.base)
        self.assertFalse(self.e.db.rows("SELECT id FROM approvals WHERE kind='publicacao'"))      # nada para o Lucas clicar
        self.assertFalse(self.e.db.rows("SELECT id FROM issues WHERE owner='lucas' AND state<>'resolved'"))
        d = self.diario(); self.assertIn("ficou de fora", d.lower()); self.assertIn("motor/guard.py", d)
        self.assertEqual(d.lower().count("ficou de fora"), 1)                                      # anota uma vez, não a cada passo

    def test_o_que_vem_antes_do_sensivel_sai_e_o_resto_espera_sem_parar_o_motor(self):
        self.feitas(("A", ("a.txt=1",)), ("B", ("motor/guard.py=G = 2",)), ("C", ("c.txt=1",)))
        a, b = self.e.g("rev-list", "--reverse", f"{self.base}..motor/work").split()[:2]
        self.assertIn("publicada", self.rodar(self.motor(), 6)); self.assertEqual(self.atual(), a[:12])
        self.assertNotEqual(self.atual(), self.cabeca())
        self.assertNotIn("publicada", self.rodar(self.motor(), 6)); self.assertEqual(self.atual(), a[:12])
        self.assertFalse(self.e.db.rows("SELECT id FROM approvals WHERE kind='publicacao'"))
        self.assertIn("motor/guard.py", self.diario())

    def test_sensivel_apagado_por_commit_seguinte_continua_de_fora(self):
        self.feitas(("A", ("a.txt=1",)), ("B", ("motor/a.py=V = 'nexus'\n",)), ("C", ("motor/a.py=V = 1\n",)))
        a = self.e.g("rev-list", "--reverse", f"{self.base}..motor/work").split()[0]
        self.rodar(self.motor(), 6)
        self.assertEqual(self.atual(), a[:12])             # o diff total A..C parece limpo, mas o commit B mexeu em coisa protegida
        self.assertIn("nexus", self.diario())

    def test_o_sim_do_lucas_pelo_painel_ainda_publica_o_sensivel(self):
        self.feitas(("A", ("a.txt=1",)), ("B", ("motor/guard.py=G = 2",)))
        release.create(self.e.ws, self.st)                       # o Lucas publicou tudo pelo botão do painel
        self.assertEqual(self.atual(), self.cabeca())
        self.assertNotIn("publicada", self.rodar(self.motor(), 3))

    def test_commit_feito_fora_do_motor_fica_de_fora_sem_pedir_nada(self):
        self.e.mission([self.e.task()])
        eng = self.motor(); eng.cfg.pop("publicacao"); self.rodar(eng, 3)
        self.grava("motor/a.py", "V = 9\n"); self.e.g("commit", "-qm", "na mao", "--", "motor/a.py")
        self.rodar(self.motor(), 4)                                  # sai só a tarefa; o commit à mão fica de fora
        self.assertNotEqual(self.atual(), self.cabeca())
        self.assertFalse(self.e.db.rows("SELECT id FROM approvals WHERE kind='publicacao'"))
        self.assertIn("fora do motor", self.diario())

    def test_historia_diferente_da_versao_em_uso_avisa_e_nao_publica(self):
        self.e.mission([self.e.task()])
        eng = self.motor(); eng.cfg.pop("publicacao"); self.rodar(eng, 2)
        release.create(self.e.ws, self.st); self.e.g("commit", "-q", "--amend", "-m", "outra historia")
        self.assertNotIn("publicada", self.rodar(self.motor(), 3))
        n = self.e.db.one("SELECT COUNT(*) n FROM issues WHERE owner='lucas' AND fingerprint LIKE 'publicacao-historia-%'")["n"]
        self.assertEqual(n, 1)

    def test_sem_politica_legivel_nao_publica(self):
        self.e.mission([self.e.task()]); os.remove(self.arq)
        self.assertNotIn("publicada", self.rodar(self.motor())); self.assertEqual(self.atual(), self.base)

    def test_com_fila_cheia_publica_em_lote(self):
        self.e.db.set_ctl("pub:ultima", str(time.time()))
        self.e.mission([self.e.task("A"), self.e.task("B", prio=9)])
        r = self.rodar(self.motor("out.txt=ok"), 3)
        self.assertLessEqual(r.count("publicada"), 1)
        self.assertFalse(self.e.db.rows("SELECT id FROM events WHERE kind='publicacao' AND data LIKE '%A%' AND data NOT LIKE '%B%'"))

    # ---- o que é sensível
    def motivos(self, **arquivos):
        from motor import publica
        antes = self.e.g("rev-parse", "HEAD")
        for rel, texto in arquivos.items():
            self.grava(rel.replace("__", "/") + ".py", texto)
        self.e.g("add", "-A"); self.e.g("commit", "-qm", "x")
        return " ".join(publica.sensiveis(self.e.ws, antes, self.e.g("rev-parse", "HEAD"), self.pol))

    def test_palavra_e_funcao_protegidas_contam_como_sensivel(self):
        self.assertEqual(self.motivos(motor__b="X = 1\n"), "")
        self.assertIn("MOTOR_CFG", self.motivos(motor__b="X = 'MOTOR_CFG'\n"))
        self.assertIn("nexus", self.motivos(motor__c="# fala com o NEXUS\n").lower())
        self.motivos(motor__a="V = 1\n\n\ndef limite_dia():\n    return 1\n\n\ndef outra():\n    return 1\n")
        self.assertEqual(self.motivos(motor__a="V = 1\n\n\ndef limite_dia():\n    return 1\n\n\ndef outra():\n    return 2\n"), "")
        self.assertIn("limite_dia", self.motivos(motor__a="V = 1\n\n\ndef limite_dia():\n    return 5\n\n\ndef outra():\n    return 2\n"))
        self.assertIn("motor/a.py", self.motivos(motor__a="V = 1\n\n\ndef limite_dia(:\n"))       # não deu para ler: sensível

    def test_arquivo_sensivel_renomeado_ou_apagado_conta(self):
        from motor import publica
        antes = self.e.g("rev-parse", "HEAD"); self.e.g("mv", "motor/guard.py", "motor/z.py"); self.e.g("commit", "-qm", "mv")
        self.assertIn("motor/guard.py", " ".join(publica.sensiveis(self.e.ws, antes, self.e.g("rev-parse", "HEAD"), self.pol)))

    def test_lista_real_cobre_o_que_o_lucas_pediu(self):
        from motor import publica, sandbox
        raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        pol = publica.politica(os.path.join(raiz, "config", "publicacao.json"))
        for arq in ("motor/resources.py", "motor/precos.py", "config/precos.json", "motor/security.py", "motor/credentials.py", ".env", "motor/secrets.py",
                    "motor/regua.py", "motor/audit_diff.py", "motor/authz.py", "motor/publica.py", "motor/release.py", "motor/guard.py", "motor/watchdog.py",
                    "config/publicacao.json"):
            self.assertTrue(sandbox._match(arq, pol["sensiveis"]), arq)
        for arq in ("tests/test_x.py", "acceptance/test_x.py", "docs/RELEASES.md", "CLAUDE.md", "AGENTS.md", ".claude/settings.json", "config/adapters.json",
                    "motor/engine_util.py", "motor/temporarios.py", "motor/cli.py", "README.md"):
            self.assertFalse(sandbox._match(arq, pol["sensiveis"]), arq)           # a ordem do Lucas: só a lista curta é sensível
        for palavra in ("MOTOR_CFG", "max_cost", "NEXUS", "a Lara", "Time Sanguíneo", "time sanguineo"):
            self.assertTrue(publica.palavra_sensivel(palavra, pol), palavra)
        for palavra in ("testes", "documentação", "função comum"):
            self.assertFalse(publica.palavra_sensivel(palavra, pol), palavra)
        self.assertTrue(sandbox._match("config/publicacao.json", sandbox.IMMUTABLE_GLOBS))      # nenhum executor muda a lista

    # ---- conferência depois de publicar e volta automática
    def test_conferencia_falha_volta_sozinho_registra_e_avisa(self):
        self.e.mission([self.e.task()])
        self.politica(fumaca=[f'"{PY}" -c "print(\'quebrou aqui\'); raise SystemExit(3)"'])
        g = self.guarda(); g.run_once(); self.assertEqual(g.release_id, self.base)
        eng = self.motor(); self.assertIn("publicada", self.rodar(eng)); nova = self.cabeca()
        open(g.heartbeat, "w").close(); g.run_once()
        self.assertTrue(g.running()); self.assertEqual((g.release_id, self.atual()), (self.base, self.base))
        self.assertTrue(release.is_bad(self.st, nova))
        i = self.e.db.one("SELECT * FROM issues WHERE fingerprint=?", (f"publicacao-volta-{nova}",))
        self.assertEqual((i["owner"], i["state"]), ("lucas", "open")); self.assertIn("quebrou aqui", i["descr"])
        self.assertIn("voltou", self.diario())
        self.assertNotIn("publicada", self.rodar(eng, 3))                 # a versão ruim não é publicada outra vez
        g.proc.kill(); g.proc.wait(timeout=10); g.run_once()              # queda logo depois da volta: a antiga não vira ruim
        self.assertTrue(g.running()); self.assertEqual(g.release_id, self.base)
        self.assertFalse(release.is_bad(self.st, self.base))
        self.assertIn("quebrou aqui", self.e.db.one("SELECT descr FROM issues WHERE id=?", (i["id"],))["descr"])

    def test_conferencia_ok_fica_registrada(self):
        self.e.mission([self.e.task()])
        g = self.guarda(); g.run_once(); self.rodar(self.motor())
        open(g.heartbeat, "w").close(); self.assertEqual(g.run_once(), "atualizado")
        self.assertEqual(g.release_id, self.cabeca())
        self.assertIn('"ok": true', self.e.db.one("SELECT data FROM events WHERE kind='publicacao_conferida'")["data"])


if __name__ == "__main__":
    unittest.main()
