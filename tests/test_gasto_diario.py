"""Gasto: teto do dia que volta sozinho, aprovação que sobe o limite de verdade, aviso em 80% e custo real de cada IA."""
import io, json, os, tempfile, time, unittest, urllib.error
from unittest import mock

from motor import adapters, issues, states
from motor.db import Db
from motor.resources import Budget
from tests.helpers import Env, PY

JSONL = [
    {"type": "thread.started", "thread_id": "x"},
    {"type": "item.completed", "item": {"id": "1", "type": "command_execution", "command": "dir", "aggregated_output": "saida do comando"}},
    {"type": "item.completed", "item": {"id": "2", "type": "agent_message", "text": "vou olhar"}},
    {"type": "item.completed", "item": {"id": "3", "type": "agent_message", "text": "VEREDITO: APROVADO\nok", "phase": "final_answer"}},
    {"type": "turn.completed", "usage": {"input_tokens": 1_100_000, "cached_input_tokens": 1_000_000, "cache_write_input_tokens": 0, "output_tokens": 10_000}},
]


class Teto(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:"); self.addCleanup(self.db.close)

    def usar(self, custo, ha=0):
        self.db.insert("usage", task_id=None, executor="x", cost=custo, seconds=0, ts=time.time() - ha)

    def test_padrao_e_dez_dolares_por_dia(self):
        self.assertEqual(Budget(self.db).limits["max_cost_day"], 10.0)

    def test_teto_do_dia_para_e_a_meia_noite_volta_sozinho(self):
        b = Budget(self.db, {"max_cost": 100, "max_cost_day": 5, "max_seconds": 9e9}); self.usar(5)
        self.assertIn("gasto de hoje", b.check())
        amanha = time.time() + 86400
        with mock.patch("motor.resources.time.time", return_value=amanha):
            self.assertIsNone(b.check())
        self.assertEqual(self.db.rows("SELECT id FROM approvals"), [])

    def test_gasto_de_ontem_nao_conta_hoje(self):
        b = Budget(self.db, {"max_cost": 100, "max_cost_day": 5}); self.usar(50, ha=86400)
        self.assertIsNone(b.check())

    def pedido(self, b):
        return issues.request_human(self.db, "despesa", b.check(), "ampliar exige Lucas")

    def test_aprovar_o_pedido_sobe_o_limite_de_verdade_e_uma_vez_so(self):
        b = Budget(self.db, {"max_cost": 20, "max_cost_day": 10}); self.usar(20.5, ha=86400)
        aid = self.pedido(b)
        self.assertIn("30.00", self.db.one("SELECT descr FROM approvals")["descr"])
        issues.approve(self.db, aid, by="lucas-painel-flutuante")
        self.assertIsNone(b.check()); self.assertEqual(b.resumo()["teto"], 30.0)
        self.assertIsNone(Budget(self.db, {"max_cost": 20}).check())          # vale depois de reiniciar
        self.usar(10, ha=86400)
        self.assertIn("40.00", b.check())                                     # o próximo pede de novo, sobre o novo limite

    def test_so_o_lucas_sobe_o_limite(self):
        b = Budget(self.db, {"max_cost": 20}); self.usar(20.5, ha=86400); aid = self.pedido(b)
        for estado in ("pending", "rejected:lucas", "approved:automatico-ordem-do-lucas", "approved:lucas:autorizacao#3"):
            self.db.exec("UPDATE approvals SET state=? WHERE id=?", (estado, aid))
            self.assertIsNotNone(b.check(), estado)

    def test_pedido_antigo_sem_o_novo_valor_nao_sobe_nada(self):
        self.db.insert("approvals", kind="despesa", descr="limite de custo atingido (40.35/40.0)", state="approved:lucas-chat", ts=1)
        self.assertEqual(Budget(self.db, {"max_cost": 20}).resumo()["teto"], 20)


class Motor(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup); self.e.mission([self.e.task()])
        self.estado = os.path.join(self.e.tmp, "estado"); os.makedirs(self.estado)

    def motor(self, **lim):
        return self.e.engine([self.e.agent("ex", "writer.py", "ok"), self.e.agent("aud", "auditor.py", "VEREDITO: APROVADO", code=False)],
                             diario=self.estado, limits=lim)

    def diario(self):
        try:
            with open(os.path.join(self.estado, "diario.jsonl"), encoding="utf-8") as fh:
                return [json.loads(x)["texto"] for x in fh]
        except OSError:
            return []

    def test_teto_do_dia_nao_incomoda_o_lucas_e_diz_como_volta(self):
        eng = self.motor(max_cost_day=1); eng.budget.record(None, "x", 1.5, 0)
        self.assertEqual(eng.step(), "limite")
        self.assertEqual(self.e.db.rows("SELECT id FROM approvals"), [])
        p = json.loads(self.e.db.get_ctl("parado"))
        self.assertIn("gasto de hoje", p["por"]); self.assertIn("meia-noite", p["voltar"])
        self.assertTrue(any(x.startswith("Parado por: ") and "Para voltar: " in x for x in self.diario()))
        eng.step(); self.assertEqual(sum(x.startswith("Parado por") for x in self.diario()), 1)
        self.e.db.exec("UPDATE usage SET ts=ts-86400")          # passou da meia-noite: o gasto ficou no dia anterior
        eng.step()
        self.assertEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")
        self.assertIn(self.e.db.get_ctl("parado"), (None, ""))

    def test_aviso_em_80_por_cento_do_dia_e_do_total_uma_vez(self):
        eng = self.motor(max_cost=9, max_cost_day=10); eng.budget.record(None, "x", 8, 0)
        for _ in range(3):
            eng.step()
        textos = [x for x in self.diario() if "80%" in x]
        self.assertEqual(len(textos), 2, self.diario())
        g = json.loads(self.e.db.get_ctl("gasto"))
        self.assertEqual((g["dia"], g["teto_dia"], g["total"], g["teto"]), (8.0, 10.0, 8.0, 9.0))


class CustoReal(unittest.TestCase):
    def test_codex_informa_o_consumo_e_so_a_resposta_final_volta(self):
        s = os.path.join(tempfile.mkdtemp(), "codex.py")
        with open(s, "w", encoding="utf-8") as fh:
            fh.write("import sys\n" + "".join(f"print({json.dumps(x)!r})\n" for x in JSONL) + "print('aviso',file=sys.stderr)\n")
        r = adapters.CommandAdapter("codex", [PY, s, "exec", "--json"], {}).run("p", os.getcwd(), timeout=60)
        self.assertEqual((r.ok, r.stdout), (True, "VEREDITO: APROVADO\nok"))
        for t in ("saida do comando", "vou olhar", "aviso"):
            self.assertIn(t, r.output)
        self.assertNotIn("turn.completed", r.output)
        # gpt-6.3-astra, o modelo que a Codex usa sem escolha: 0,1 M a 8 + 1 M em cache a 0,40 + 0,01 M a 40
        self.assertAlmostEqual(r.cost, 0.8 + 0.4 + 0.4, places=4)

    def test_erro_da_codex_continua_reconhecido(self):
        s = os.path.join(tempfile.mkdtemp(), "codex.py")
        linha = json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit."}})
        with open(s, "w", encoding="utf-8") as fh:
            fh.write(f"import sys\nprint({linha!r})\nsys.exit(1)\n")
        r = adapters.CommandAdapter("codex", [PY, s, "exec", "--json"], {}).run("p", os.getcwd(), timeout=60)
        self.assertFalse(r.ok); self.assertTrue(states.is_quota(r.output))

    def test_codex_configurada_sempre_pede_o_consumo(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "adapters.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump([{"name": "codex", "argv": ["codex", "exec", "-s", "workspace-write", "-"], "audit_argv": ["codex", "exec", "-"],
                        "capabilities": {"code": True}}], fh)
        a = adapters.load_registry(p)["codex"]
        self.assertEqual(a.argv, ["codex", "exec", "--json", "-s", "workspace-write", "-"])
        self.assertIn("--json", a.audit_argv)

    def deepseek(self, resposta, agora=None):
        cofre = mock.Mock(get=lambda n: "chave-de-teste", has=lambda n: True)
        lado = {"side_effect": resposta} if isinstance(resposta, Exception) else {"return_value": io.BytesIO(json.dumps(resposta).encode())}
        with mock.patch.object(adapters, "_credentials", return_value=cofre), mock.patch("urllib.request.urlopen", **lado):
            return adapters.DeepSeekAdapter().run("p")

    def test_deepseek_registra_o_custo_da_chamada(self):
        r = self.deepseek({"model": "deepseek-flash", "choices": [{"message": {"content": "ok"}}],
                           "usage": {"prompt_tokens": 1_000_000, "prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 1_000_000, "completion_tokens": 0}})
        self.assertTrue(r.ok); self.assertIn(round(r.cost, 4), (0.15, 0.30))        # fora do pico é a metade

    def test_erro_exato_da_deepseek(self):
        def http(cod, msg):
            return urllib.error.HTTPError("https://x", cod, "n", {}, io.BytesIO(json.dumps({"error": {"message": msg}}).encode()))
        r = self.deepseek(http(402, "Insufficient Balance"))
        self.assertIn("HTTP 402", r.output); self.assertIn("Insufficient Balance", r.output); self.assertTrue(states.is_quota(r.output))
        r = self.deepseek(http(503, "Service overloaded")); self.assertIn("HTTP 503", r.output); self.assertTrue(states.is_connection(r.output))
        r = self.deepseek(http(401, "chave-de-teste invalida")); self.assertIn("HTTP 401", r.output); self.assertNotIn("chave-de-teste", r.output)
        r = self.deepseek(urllib.error.URLError("getaddrinfo failed")); self.assertIn("getaddrinfo failed", r.output)


if __name__ == "__main__":
    unittest.main()
