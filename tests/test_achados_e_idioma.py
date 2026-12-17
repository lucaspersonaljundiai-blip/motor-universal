"""Ordem do Lucas (17/12): o motor não fabrica trabalho para si mesmo e o detector de idioma não rejeita português comum."""
import os, unittest

from motor import backlog, engine, issues, regua
from tests import test_auditoria_regua as _regua


class _Base(unittest.TestCase):       # só os auxiliares da régua, sem herdar (e repetir) os testes dela
    setUp, motor, rodar, tarefa = (getattr(_regua.Regua, n) for n in ("setUp", "motor", "rodar", "tarefa"))

APROVA = "VEREDITO: APROVADO\nO trabalho está correto e o teste passou.\nACHADOS FORA DO ESCOPO:\n"
COSMETICO = "- arquivo: outro.py | trecho: def f | o que mudar: renomear a função | viola: nenhum"
DEFEITO = "- arquivo: outro.py | trecho: def f | o que mudar: a função perde dados quando o disco enche | viola: nenhum"
SO_TESTE = "- [SÓ TESTE] Nenhum teste cobre o caso de lista vazia"
INGLES = "VEREDITO: APROVADO\nThe change looks right and every check passes without any problem at all.\nNothing else needs fixing here."


class Idioma(unittest.TestCase):
    def fora(self, texto):
        return engine._fora_do_portugues(texto)

    def test_portugues_comum_nao_e_rejeitado(self):
        for frase in ("O executor alterou somente engine.py conforme pedido.",
                      "VEREDITO: APROVADO\nA correção resolve a causa. O texto pode mudar: causa diferente, lista de tarefas.",
                      "VEREDITO: APROVADO\nO pedido é uma nota: \"comportamento aceitável, mas digno de nota\". Nada a corrigir.",
                      "VEREDITO: REPROVADO\nO executor apenas mudou o arquivo de teste e o código continua igual."):
            self.assertFalse(self.fora(frase), frase)

    def test_outro_idioma_ou_outra_escrita_continua_rejeitado(self):
        self.assertTrue(self.fora(INGLES))
        self.assertTrue(self.fora("VEREDITO: APROVADO\nИсполнитель изменил только нужный файл, тесты проходят успешно."))
        self.assertTrue(self.fora("VEREDITO: APROVADO\n执行者只修改了需要的文件并且所有测试都通过了没有任何问题"))

    def test_uma_frase_estranha_no_meio_do_portugues_nao_condena(self):
        self.assertFalse(self.fora("VEREDITO: APROVADO\nO executor corrigiu a causa do defeito. Os testes passaram todos. "
                                   "The commit message follows upstream conventions. Não há mais nada para mudar no arquivo."))


class IdiomaNaoTrava(_Base):
    def test_depois_de_dois_inconclusivos_por_idioma_o_veredito_vale(self):
        eng = self.motor(INGLES)
        vistos = []
        for _ in range(3):
            vistos.append(eng.step())
            self.e.db.exec("UPDATE control SET value='0' WHERE key LIKE 'audit_after:%'")      # sem esperar o intervalo
        self.assertEqual([a["verdict"] for a in self.e.db.rows("SELECT verdict FROM audits ORDER BY id")],
                         ["inconclusivo", "inconclusivo", "aprovado"], vistos)
        self.assertEqual(self.tarefa()["state"], "done")


class Achados(_Base):
    def anotacoes(self):
        try:
            return open(os.path.join(self.e.ws, "motor", "ANOTACOES.md"), encoding="utf-8").read()
        except OSError:
            return ""

    def achados(self):
        return self.e.db.rows("SELECT * FROM issues WHERE fingerprint LIKE 'aud-fora-%'")

    def test_achado_cosmetico_vai_para_anotacoes_e_nao_vira_tarefa(self):
        self.motor(APROVA + COSMETICO).step()
        self.assertEqual(self.tarefa()["state"], "done")
        self.assertFalse(self.achados())
        self.assertIn("renomear a função", self.anotacoes()); self.assertIn("T1", self.anotacoes())

    def test_so_teste_vai_para_anotacoes_e_nao_vira_pedido_ao_lucas(self):
        self.motor(APROVA + SO_TESTE).step()
        self.assertFalse(self.achados())
        self.assertFalse(self.e.db.rows("SELECT id FROM issues WHERE owner='lucas' AND state<>'resolved'"))
        self.assertIn("lista vazia", self.anotacoes())

    def test_defeito_de_verdade_continua_virando_tarefa(self):
        self.motor(APROVA + DEFEITO).step()
        i = self.achados()
        self.assertEqual([(x["owner"], x["state"]) for x in i], [("motor", "open")])
        self.assertIn("perde dados", i[0]["descr"]); self.assertNotIn("perde dados", self.anotacoes())

    def nascida_de(self, geracoes):
        """Renomeia a tarefa para OC<n>, nascida de uma corrente de achados com `geracoes` elos."""
        pai = "T0"
        for n in range(geracoes):
            iid = issues.open_issue(self.e.db, "ERRO", f"Achado fora do escopo de {pai} (auditoria): algo quebra {n}", "baixa",
                                    mandatory=False, owner="motor", fingerprint=f"aud-fora-elo{n}")
            self.e.db.exec("UPDATE issues SET state='resolved' WHERE id=?", (iid,))
            pai = f"OC{iid}"
        self.e.db.exec("UPDATE tasks SET key=?", (pai,))

    def test_corrente_de_achados_para_na_segunda_geracao(self):
        self.nascida_de(1); self.motor(APROVA + DEFEITO).step()
        self.assertEqual(len([x for x in self.achados() if x["state"] == "open"]), 1)        # 1ª geração ainda pode gerar

    def test_terceira_geracao_so_anota(self):
        self.nascida_de(2); self.motor(APROVA + DEFEITO).step()
        self.assertFalse([x for x in self.achados() if x["state"] == "open"])
        self.assertIn("perde dados", self.anotacoes())

    def test_fila_automatica_ignora_achado_antigo_que_nao_e_defeito(self):
        a = issues.open_issue(self.e.db, "ERRO", "Achado fora do escopo de OC9 (auditoria): o comentário podia ser mais claro", "baixa",
                              mandatory=False, owner="motor", fingerprint="aud-fora-velho1")
        b = issues.open_issue(self.e.db, "ERRO", "Achado fora do escopo de OC9 (auditoria): a gravação falha e perde dados com disco cheio",
                              "baixa", mandatory=False, owner="motor", fingerprint="aud-fora-velho2")
        ids = [r["id"] for r in backlog.candidatas(self.e.db)]
        self.assertNotIn(a, ids); self.assertIn(b, ids)

    def test_classificacao(self):
        for t in ("", "Nenhum.", "renomear a função", "o comentário está desatualizado", "falta documentação da função",
                  "[SÓ TESTE] nenhum teste cobre o caso", "a heurística é frágil; sem ação", "não é defeito, só registro"):
            self.assertFalse(regua.defeito_de_verdade(t), t)
        for t in ("a função perde dados quando o disco enche", "o segredo aparece no log", "a chamada quebra com lista vazia",
                  "o custo é contado duas vezes", "falha de segurança: o caminho escapa da pasta"):
            self.assertTrue(regua.defeito_de_verdade(t), t)


class NuncaChamaOLucas(_Base):
    """Ordem do Lucas (17/12), defeitos 3 e 4: o motor nunca para esperando por ele."""
    def chamados(self, db=None):
        db = db or self.e.db
        return db.rows("SELECT id FROM approvals WHERE state='pending'") + db.rows("SELECT id FROM issues WHERE owner='lucas' AND state<>'resolved'")

    def test_tres_reprovacoes_com_testes_passando_aprova_sem_pedir(self):
        eng = self.motor(_regua.REPROVA + _regua.ACHADO, limits={"max_attempts_per_task": 9})
        self.assertEqual([eng.step() for _ in range(2)], ["auditoria-reprovada", "auditoria-reprovada"])
        eng.step(); self.rodar(eng, 3)
        self.assertEqual(self.tarefa()["state"], "done")
        self.assertFalse(self.chamados())
        nota = open(os.path.join(self.e.ws, "motor", "ANOTACOES.md"), encoding="utf-8").read()
        self.assertIn("gravar também a data", nota); self.assertIn("T1", nota)

    def test_tres_reprovacoes_no_limite_de_tentativas_nao_aprova(self):
        eng = self.motor(_regua.REPROVA + _regua.ACHADO, limits={"max_attempts_per_task": 3})
        for _ in range(3):
            eng.step()
        self.rodar(eng, 3)
        self.assertEqual(self.tarefa()["state"], "blocked")           # chegou ao limite: deixada de lado, nunca aprovada pela régua
        self.assertFalse(self.chamados())
        self.assertIsNone(self.e.db.one("SELECT id FROM audits WHERE verdict='aprovado'"))
        self.assertEqual(self.e.db.one("SELECT COUNT(*) n FROM attempts")["n"], 3)

    def test_tres_reprovacoes_tocando_sensivel_deixa_de_lado_e_segue(self):
        import json
        from tests.helpers import Env
        e = Env(); self.addCleanup(e.cleanup)
        for n, c in (("conta.py", _regua.CONTA), ("escreve.py", _regua.ESCREVE)):
            with open(os.path.join(e.scripts, n), "w", encoding="utf-8") as fh:
                fh.write(c)
        pol = os.path.join(e.tmp, "publicacao.json")
        with open(pol, "w", encoding="utf-8") as fh:
            json.dump({"ligado": False, "sensiveis": ["out.txt"], "funcoes": {}, "palavras": ["MOTOR_CFG"], "testes": ["x"], "fumaca": ["x"]}, fh)
        e.mission([e.task("A", prio=1), e.task("B", prio=5)])
        eng = e.engine([e.agent("ex", "escreve.py", os.path.join(e.tmp, "pedidos"), "muda", audit=False),
                        e.agent("aud", "conta.py", os.path.join(e.tmp, "chamadas"), _regua.REPROVA + _regua.ACHADO, code=False)],
                       limits={"max_attempts_per_task": 9}, publicacao={"estado": os.path.join(e.tmp, "st"), "politica": pol})
        vistos = [eng.step() for _ in range(5)]
        a, b = (e.db.one("SELECT * FROM tasks WHERE key=?", (k,)) for k in "AB")
        self.assertEqual(a["state"], "blocked", vistos)
        self.assertFalse(self.chamados(e.db))
        self.assertGreater(b["attempts"], 0, vistos)                 # o motor pegou a próxima

    def test_setima_tentativa_nunca_comeca(self):
        from tests.helpers import Env
        e = Env(); self.addCleanup(e.cleanup); e.mission([e.task()])
        eng = e.engine([e.agent("ex", "writer.py", "errado"), e.agent("aud", "auditor.py", "VEREDITO: APROVADO", code=False)])
        for _ in range(9):
            eng.step()
        conta = lambda: e.db.one("SELECT COUNT(*) n FROM attempts")["n"]
        self.assertEqual(conta(), 6); self.assertEqual(e.db.one("SELECT state FROM tasks")["state"], "blocked")
        self.assertFalse(self.chamados(e.db))
        e.db.set_ctl(f"ciclo:{e.db.one('SELECT id FROM tasks')['id']}", "999")          # "ciclo novo" não zera mais a conta
        e.db.exec("UPDATE tasks SET state='ready'")
        for _ in range(3):
            eng.step()
        self.assertEqual(conta(), 6); self.assertEqual(e.db.one("SELECT state FROM tasks")["state"], "blocked")


if __name__ == "__main__":
    unittest.main()
