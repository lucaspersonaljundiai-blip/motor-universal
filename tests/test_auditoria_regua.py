"""Régua da auditoria: o teste de aceite decide; o auditor só fala, com referência; no máximo duas voltas."""
import os, unittest

from motor import adapters
from tests.helpers import Env

ACHADO = "- arquivo: out.txt | trecho: ok | o que mudar: gravar também a data na segunda linha | viola: critério da tarefa"
FORA = "- arquivo: outro.py | trecho: def f | o que mudar: renomear a função | viola: nenhum"
REPROVA = "VEREDITO: REPROVADO\nFALHAS NO ESCOPO:\n"
CONTA = "import sys\nsys.stdin.read()\nopen(sys.argv[1],'a').write('x')\nprint(sys.argv[2])\n"
# cada execução muda o código (uma linha em branco a mais) e guarda o pedido que recebeu
ESCREVE = ("import sys\np=sys.stdin.read()\nopen(sys.argv[1],'a',encoding='utf-8').write(p+'\\n#FIM#\\n')\n"
           "n=open(sys.argv[1],encoding='utf-8').read().count('#FIM#') if sys.argv[2]=='muda' else 0\n"
           "open('out.txt','w').write('ok'+'\\n'*n)\n")


class Regua(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        for n, c in (("conta.py", CONTA), ("escreve.py", ESCREVE)):
            with open(os.path.join(self.e.scripts, n), "w", encoding="utf-8") as fh:
                fh.write(c)
        self.chamadas, self.pedidos = (os.path.join(self.e.tmp, n) for n in ("chamadas", "pedidos"))
        self.e.mission([self.e.task()])

    def motor(self, resposta, modo="muda", **cfg):
        return self.e.engine([self.e.agent("ex", "escreve.py", self.pedidos, modo, audit=False),
                              self.e.agent("aud", "conta.py", self.chamadas, resposta, code=False)], **cfg)

    def rodar(self, eng, n=12):
        for _ in range(n):
            r = eng.step()
            if r in ("aguardando-humano", "ocioso", "sem-missão"):
                break

    def n_auditorias(self):
        return os.path.getsize(self.chamadas) if os.path.exists(self.chamadas) else 0

    def tarefa(self):
        return self.e.db.one("SELECT * FROM tasks")

    def test_testes_passam_e_so_ha_achado_fora_do_escopo_aprova_sozinho(self):
        self.motor("VEREDITO: REPROVADO\nACHADOS FORA DO ESCOPO:\n" + FORA).step()
        self.assertEqual(self.tarefa()["state"], "done")
        self.assertEqual(self.e.db.one("SELECT verdict FROM audits")["verdict"], "aprovado")
        # ordem do Lucas (17/12): achado que não é defeito (renomear) não vira ocorrência; fica nas anotações
        self.assertIsNone(self.e.db.one("SELECT * FROM issues WHERE descr LIKE '%renomear a função%'"))
        self.assertIn("renomear a função", open(os.path.join(self.e.ws, "motor", "ANOTACOES.md"), encoding="utf-8").read())

    def test_achado_sem_referencia_e_fora_do_escopo_mesmo_na_secao_do_escopo(self):
        for achado in ("- o nome da função podia ser melhor",
                       "- arquivo: out.txt | trecho: ok | o que mudar: usar outro nome | viola: nada",
                       "- arquivo: out.txt | trecho: ok | o que mudar: usar outro nome"):
            with self.subTest(achado):
                e = Env(); self.addCleanup(e.cleanup); e.mission([e.task()])
                e.engine([e.agent("ex", "writer.py", "ok", audit=False), e.agent("aud", "auditor.py", REPROVA + achado, code=False)]).step()
                self.assertEqual(e.db.one("SELECT state FROM tasks")["state"], "done")
                self.assertEqual(e.db.one("SELECT COUNT(*) n FROM issues WHERE descr LIKE 'Achado fora do escopo%'")["n"], 0)
                self.assertIn("nome", open(os.path.join(e.ws, "motor", "ANOTACOES.md"), encoding="utf-8").read())     # só anotado

    def test_lista_do_auditor_chega_inteira_ao_executor(self):
        longo = ACHADO.replace("a data", "a data " + "com todos os detalhes " * 120)
        eng = self.motor(REPROVA + longo + "\n" + ACHADO.replace("out.txt", "b.txt"))
        self.assertEqual(eng.step(), "auditoria-reprovada")
        eng.step()
        segundo = open(self.pedidos, encoding="utf-8").read().split("#FIM#")[1]
        self.assertIn(longo, segundo)
        self.assertIn(ACHADO.replace("out.txt", "b.txt"), segundo)
        self.assertIn("SOMENTE", segundo)

    def test_trava_na_terceira_reprovacao_e_chama_o_lucas_sem_gastar_mais(self):
        eng = self.motor(REPROVA + ACHADO, limits={"max_attempts_per_task": 9})
        self.assertEqual([eng.step() for _ in range(3)], ["auditoria-reprovada", "auditoria-reprovada", "bloqueada"])
        self.rodar(eng, 4)
        self.assertEqual((self.tarefa()["state"], self.n_auditorias()), ("blocked", 3))
        p = self.e.db.one("SELECT * FROM approvals WHERE kind='bloqueio'")
        self.assertEqual(p["state"], "pending")
        self.assertIn("gravar também a data", p["descr"])                        # o resumo diz o que falta
        self.assertNotIn("limite de tentativas acabou", p["descr"])       # o painel só libera sozinho essa frase
        from motor import issues
        issues.approve(self.e.db, p["id"], by="lucas")                    # liberada por ele: novo ciclo de voltas
        self.assertEqual(eng.step(), "auditoria-reprovada")

    def test_codigo_igual_nao_e_auditado_de_novo(self):
        eng = self.motor(REPROVA + ACHADO, modo="igual", limits={"max_attempts_per_task": 9})
        self.rodar(eng)
        self.assertEqual(self.n_auditorias(), 1)
        self.assertEqual(self.tarefa()["state"], "blocked")

    def test_auditoria_nao_grava_no_projeto(self):
        for vcs in (True, False):
            with self.subTest(vcs=vcs):
                e = Env(); self.addCleanup(e.cleanup); e.mission([e.task()])
                e.engine([e.agent("ex", "writer.py", "ok", audit=False), e.agent("bad", "meddling_auditor.py", code=False)],
                         use_vcs=vcs, require_push=vcs).step()
                self.assertEqual(open(os.path.join(e.ws, "out.txt")).read(), "ok")
                self.assertEqual(e.db.one("SELECT verdict FROM audits")["verdict"], "inconclusivo")

    def test_programa_auditor_so_roda_em_modo_de_leitura(self):
        f = adapters.somente_leitura
        self.assertIn("read-only", f(["codex", "exec", "-"]))
        self.assertNotIn("workspace-write", f(["codex.exe", "exec", "-s", "workspace-write", "-"]))
        c = f(["claude", "-p", "--permission-mode", "acceptEdits"])
        self.assertEqual(c[c.index("--permission-mode") + 1], "plan")
        self.assertIn("Edit", c[c.index("--disallowedTools") + 1])
        self.assertNotIn("--dangerously-skip-permissions", f(["claude", "-p", "--dangerously-skip-permissions"]))
        self.assertEqual(f(["outro", "x"]), ["outro", "x"])

    def test_reprovacao_sem_nenhum_problema_escrito_nao_decide(self):
        self.motor("VEREDITO: REPROVADO").step()
        self.assertEqual(self.e.db.one("SELECT verdict FROM audits")["verdict"], "inconclusivo")
        self.assertNotEqual(self.tarefa()["state"], "done")

    def test_resposta_sem_veredito_nao_decide(self):
        self.motor("acho que está bom").step()
        self.assertEqual(self.e.db.one("SELECT verdict FROM audits")["verdict"], "inconclusivo")

    def test_aprovacao_nao_perde_anotacao_sem_referencia(self):
        from motor import regua
        self.assertEqual(regua.separar("VEREDITO: APROVADO\nFALHAS NO ESCOPO:\n- o desconto parece errado acima de 10 itens", False),
                         ([], ["o desconto parece errado acima de 10 itens"]))
        for vazio in ("Nenhuma.", "- Nenhuma falha encontrada no escopo.", "Não há falhas.", "- Sem problemas"):
            self.assertEqual(regua.separar("VEREDITO: APROVADO\nFALHAS NO ESCOPO:\n" + vazio, False), ([], []), vazio)

    def test_aprovado_com_problema_do_escopo_nao_passa(self):
        self.assertEqual(self.motor("VEREDITO: APROVADO\nFALHAS NO ESCOPO:\n" + ACHADO).step(), "auditoria-reprovada")


if __name__ == "__main__":
    unittest.main()
