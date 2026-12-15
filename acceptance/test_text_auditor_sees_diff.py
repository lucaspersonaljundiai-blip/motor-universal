"""Ocorrencia 172: auditor so-texto (sem acesso a arquivos, como o DeepSeek) precisa receber o codigo mudado.
Sem o diff completo da tarefa ele nem e chamado e a auditoria fica inconclusiva, nunca aprovada."""
import os, unittest

from motor.adapters import CommandAdapter
from tests.helpers import Env, PY

MARCA = "conteudo-da-tarefa-5521"
# auditor so-texto: guarda o que recebeu (fora do projeto) e aprova so se o conteudo mudado veio no pedido
TEXT_AUDITOR = ("import sys\np = sys.stdin.read()\nopen(sys.argv[1], 'w', encoding='utf-8').write(p)\n"
                f"print('VEREDITO: APROVADO' if '{MARCA}' in p else 'VEREDITO: REPROVADO')\n")


class TextAuditorSeesDiffTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup)
        with open(os.path.join(self.e.scripts, "text_aud.py"), "w") as fh:
            fh.write(TEXT_AUDITOR)
        self.seen = os.path.join(self.e.tmp, "visto.txt")
        self.aud = CommandAdapter("txt", [PY, os.path.join(self.e.scripts, "text_aud.py"), self.seen],
                                  {"code": False, "audit": True, "files": False, "vendor": "txt"})
        self.e.mission([self.e.task("A")])

    def worker(self):
        return self.e.agent("w", "filewriter.py", "out.txt=ok", f"nota.txt={MARCA}", audit=False)

    def test_text_auditor_receives_the_changed_code(self):
        self.e.engine([self.worker(), self.aud]).step()
        self.assertEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")
        with open(self.seen, encoding="utf-8") as fh:
            p = fh.read()
        self.assertIn(MARCA, p)
        self.assertIn("nota.txt", p)

    def test_without_the_full_diff_the_text_auditor_is_not_called(self):
        self.e.engine([self.worker(), self.aud], audit_diff_limit=10).step()
        self.assertNotEqual(self.e.db.one("SELECT state FROM tasks")["state"], "done")
        self.assertFalse(os.path.exists(self.seen))          # nao recebeu pedido parcial
        verdicts = [r["verdict"] for r in self.e.db.rows("SELECT verdict FROM audits")]
        self.assertEqual(verdicts, ["inconclusivo"])

    def test_deepseek_is_declared_text_only(self):
        from motor.adapters import DeepSeekAdapter
        self.assertIs(DeepSeekAdapter.capabilities.get("files"), False)


if __name__ == "__main__":
    unittest.main()
