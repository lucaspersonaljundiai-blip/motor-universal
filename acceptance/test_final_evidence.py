"""Achado 6: a auditoria de cobertura so aceita prova de testes e, com versionamento, publicacao confirmada."""
import json, unittest

from motor import planner
from tests.helpers import Env


class FinalAuditEvidenceTests(unittest.TestCase):
    def run_task(self, e, **cfg):
        planner.create_mission(e.db, json.dumps({"title": "t", "requirements": [{"key": "R", "text": "r"}],
                                                 "tasks": [e.task("A", reqs=["R"])]}))
        eng = e.engine([e.agent("w", "writer.py", "ok", audit=False),
                        e.agent("a", "auditor.py", "VEREDITO: APROVADO", code=False)], **cfg)
        eng.step()
        return eng

    def test_unconfirmed_publication_is_not_complete(self):
        e = Env(remote=False); self.addCleanup(e.cleanup)
        eng = self.run_task(e, require_push=False)
        self.assertFalse(eng.coverage_audit(1)["complete"])

    def test_missing_test_evidence_is_not_complete(self):
        e = Env(); self.addCleanup(e.cleanup)
        eng = self.run_task(e)
        self.assertTrue(eng.coverage_audit(1)["complete"])
        e.db.update("missions", 1, state="active")
        e.db.exec("DELETE FROM evidence WHERE kind='testes'")
        self.assertFalse(eng.coverage_audit(1)["complete"])


if __name__ == "__main__":
    unittest.main()
