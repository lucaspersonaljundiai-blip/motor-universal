import sys, tempfile, unittest
from motor.adapters import run_monitored


FALHA = "- arquivo: a.py | trecho: x | o que mudar: corrigir | viola: critério da tarefa\n"


class StdoutSeparated(unittest.TestCase):
    def test_final_answer_is_kept_apart_from_stderr_noise(self):
        code = ("import sys; sys.stderr.write('WARNING: ruido\\nVEREDITO: APROVADO (eco)\\n'); sys.stderr.flush();"
                "print('VEREDITO: REPROVADO'); print('motivo')")
        r = run_monitored([sys.executable, "-c", code], ".", None, None, 60)
        self.assertTrue(r.ok)
        self.assertEqual(r.stdout.splitlines()[0], "VEREDITO: REPROVADO")
        self.assertNotIn("ruido", r.stdout)
        self.assertIn("ruido", r.output)


class VerdictFromFinalAnswer(unittest.TestCase):
    def run_audit(self, output, stdout, attempts=1):
        import json
        from motor.adapters import Result
        from motor.db import Db
        from motor.engine import Engine
        db = Db(":memory:")
        tid = db.insert("tasks", mission_id=1, key="T", title="t", spec="{}", checkpoint="{}", state="awaiting_audit", executor="a")
        for _ in range(attempts):
            db.insert("attempts", task_id=tid, executor="a", strategy=0, started=0)
        aud = type("A", (), {"name": "b", "run": lambda s, *a, **k: Result(True, output, stdout=stdout)})()
        e = Engine.__new__(Engine)
        e.db, e.cfg, e.workdir = db, {}, tempfile.mkdtemp()
        e.pick_auditor = lambda t: aud
        e._instructions = lambda: ""
        e._invalidate_dependents = lambda *a: None
        e._finalize = lambda t: "finalizou"
        e.budget = type("B", (), {"limits": {"max_attempts_per_task": 4}, "record": lambda *a: None})()
        return e._audit_stage(db.one("SELECT * FROM tasks WHERE id=?", (tid,))), db

    def test_approval_surrounded_by_noise_is_approval(self):
        r, db = self.run_audit("WARNING: x\nVEREDITO: APROVADO\n", "VEREDITO: APROVADO\nok\n")
        self.assertEqual(r, "finalizou")

    def test_echo_in_transcript_never_approves(self):
        r, db = self.run_audit("VEREDITO: APROVADO\n", "VEREDITO: REPROVADO\n" + FALHA)
        self.assertEqual(r, "auditoria-reprovada")

    def test_rejection_at_attempt_limit_blocks(self):
        r, db = self.run_audit("x", "VEREDITO: REPROVADO\n" + FALHA, attempts=4)
        self.assertEqual(r, "bloqueada")
        self.assertEqual(db.one("SELECT state FROM tasks")["state"], "blocked")
