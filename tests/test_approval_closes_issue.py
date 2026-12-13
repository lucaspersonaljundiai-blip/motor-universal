import unittest

from motor import issues
from tests.helpers import Env


class ApprovalClosesIssueTests(unittest.TestCase):
    def setUp(self):
        self.e = Env(); self.addCleanup(self.e.cleanup); self.db = self.e.db

    def states(self):
        return [r["state"] for r in self.db.rows("SELECT state FROM issues WHERE owner='lucas' ORDER BY id")]

    def test_human_approval_resolves_its_pendency_with_evidence(self):
        a = issues.request_human(self.db, "download", "baixar X", "sem isso nao roda")
        issues.request_human(self.db, "download", "baixar Y", "outro")
        issues.approve(self.db, a, by="lucas-painel")
        self.assertEqual(self.states(), ["resolved", "open"])
        ev = self.db.one("SELECT content FROM evidence WHERE kind='aprovacao_humana'")
        self.assertIn(f"pedido#{a}", ev["content"])

    def test_unapproved_request_keeps_pendency_open(self):
        a = issues.request_human(self.db, "download", "baixar X", "x")
        self.assertEqual(issues.close_human_issue(self.db, a), [])
        self.db.exec("UPDATE approvals SET state='rejected:lucas' WHERE id=?", (a,))
        issues.approve(self.db, a)
        self.assertEqual(self.states(), ["open"])


if __name__ == "__main__":
    unittest.main()
