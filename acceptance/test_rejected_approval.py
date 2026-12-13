"""Achado 4: pedido rejeitado nunca concede autorizacao, mesmo se uma aprovacao chegar em seguida."""
import unittest

from motor import authz, issues
from motor.db import Db


def reject(db, aid):
    db.exec("UPDATE approvals SET state='rejected:lucas-painel' WHERE id=? AND state='pending'", (aid,))


class RejectedApprovalTests(unittest.TestCase):
    def test_rejected_bundle_grants_nothing(self):
        db = Db(":memory:")
        aid = authz.request_bundle(db, ["commit", "push"], "r", ["motor/work"])
        reject(db, aid)
        issues.approve(db, aid, by="lucas")
        self.assertIsNone(authz.permits(db, "push", "r", "motor/work"))

    def test_rejected_permission_grants_nothing(self):
        db = Db(":memory:")
        aid = issues.request_human(db, "permissao", "[T1] escrever", "w")
        reject(db, aid)
        issues.approve(db, aid, by="lucas")
        self.assertIsNone(authz.find(db, "permissao", "[T1] escrever"))


if __name__ == "__main__":
    unittest.main()
