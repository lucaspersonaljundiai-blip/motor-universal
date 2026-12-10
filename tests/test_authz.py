import time, unittest
from motor import authz, issues
from motor.db import Db


class AuthzTests(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:")

    def test_approved_request_is_remembered_and_not_asked_again(self):
        a1 = issues.request_human(self.db, "permissao", "[T1] executor X pediu permissão: escrever", "why", 1)
        issues.approve(self.db, a1, by="lucas")
        a2 = issues.request_human(self.db, "permissao", "[T1] executor X pediu permissão: escrever", "why", 1)
        self.assertNotEqual(a1, a2)
        self.assertTrue(self.db.one("SELECT state FROM approvals WHERE id=?", (a2,))["state"].startswith("approved:lucas"))
        self.assertEqual(self.db.rows("SELECT id FROM approvals WHERE state='pending'"), [])

    def test_different_request_still_asks(self):
        a1 = issues.request_human(self.db, "permissao", "[T1] a", "why")
        issues.approve(self.db, a1)
        a2 = issues.request_human(self.db, "permissao", "[T1] b", "why")
        self.assertEqual(self.db.one("SELECT state FROM approvals WHERE id=?", (a2,))["state"], "pending")

    def test_expiry_revoke_and_max_uses(self):
        i = authz.grant(self.db, "permissao", "x*", ttl=-1)
        self.assertIsNone(authz.find(self.db, "permissao", "xyz"))
        j = authz.grant(self.db, "permissao", "y*", max_uses=1)
        authz.consume(self.db, authz.find(self.db, "permissao", "y1"))
        self.assertIsNone(authz.find(self.db, "permissao", "y1"))
        k = authz.grant(self.db, "permissao", "z*")
        authz.revoke(self.db, k)
        self.assertIsNone(authz.find(self.db, "permissao", "z1"))

    def test_refuses_broad_scope_and_never_kinds(self):
        with self.assertRaises(ValueError):
            authz.grant(self.db, "permissao", "*")
        for k in ("emergencia", "pausa", "release_producao"):
            with self.assertRaises(ValueError):
                authz.grant(self.db, k, "algo")

    def test_wildcards_in_description_do_not_widen_scope(self):
        a = issues.request_human(self.db, "permissao", "[T] pediu *", "w")
        issues.approve(self.db, a)
        b = issues.request_human(self.db, "permissao", "[T] pediu rm -rf", "w")
        self.assertEqual(self.db.one("SELECT state FROM approvals WHERE id=?", (b,))["state"], "pending")


class DevVsProduction(unittest.TestCase):
    def test_dev_approval_gets_7_day_ttl_audit_and_revocation(self):
        db = Db(":memory:")
        a = issues.request_human(db, "dev_push", "push motor/work com suite OK", "w")
        issues.approve(db, a, by="lucas-painel")
        cov = authz.find(db, "dev_push", "push motor/work com suite OK")
        self.assertIsNotNone(cov)
        self.assertAlmostEqual(cov["expires"] - cov["ts"], authz.DEV_TTL, delta=5)
        self.assertEqual(cov["source"], f"pedido#{a}")
        self.assertTrue(db.rows("SELECT id FROM events WHERE kind='authorization_granted'"))
        authz.revoke(db, cov["id"])
        self.assertIsNone(authz.find(db, "dev_push", "push motor/work com suite OK"))

    def test_production_release_approval_is_never_remembered(self):
        db = Db(":memory:")
        a = issues.request_human(db, "release_producao", "release X", "w")
        issues.approve(db, a)
        b = issues.request_human(db, "release_producao", "release X", "w")
        self.assertEqual(db.one("SELECT state FROM approvals WHERE id=?", (b,))["state"], "pending")


class BundleTests(unittest.TestCase):
    REPO = "motor-universal"

    def setUp(self):
        self.db = Db(":memory:")
        self.aid = authz.request_bundle(self.db, ["programacao", "testes", "commit", "push"], self.REPO, ["motor/work"])

    def test_nothing_before_human_approval(self):
        self.assertIsNone(authz.permits(self.db, "push", self.REPO, "motor/work"))

    def test_equivalent_operations_covered_after_approval_regardless_of_text(self):
        issues.approve(self.db, self.aid, by="lucas-painel")
        for op in ("programacao", "testes", "commit", "push"):
            self.assertIsNotNone(authz.permits(self.db, op, self.REPO, "motor/work"))
        self.assertTrue(self.db.rows("SELECT id FROM events WHERE kind='authorization_used'"))

    def test_other_branch_repo_or_op_not_covered(self):
        issues.approve(self.db, self.aid)
        self.assertIsNone(authz.permits(self.db, "push", self.REPO, "main"))
        self.assertIsNone(authz.permits(self.db, "push", "outro-repo", "motor/work"))
        self.assertIsNone(authz.permits(self.db, "correcao", self.REPO, "motor/work"))
        self.assertIsNone(authz.permits(self.db, "release_producao", self.REPO, "motor/work"))

    def test_bundle_refuses_production_and_expires(self):
        with self.assertRaises(ValueError):
            authz.request_bundle(self.db, ["push", "release_producao"], self.REPO, ["motor/work"])
        issues.approve(self.db, self.aid)
        later = time.time() + 8 * 86400
        self.assertIsNone(authz.find(self.db, "dev:push", f"{self.REPO}@motor/work", now=later))

    def test_revoke_bundle_entry(self):
        issues.approve(self.db, self.aid)
        a = authz.permits(self.db, "push", self.REPO, "motor/work")
        authz.revoke(self.db, a["id"])
        self.assertIsNone(authz.permits(self.db, "push", self.REPO, "motor/work"))


if __name__ == "__main__":
    unittest.main()


class EngineGateTests(unittest.TestCase):
    """Porta _authorized do motor: consulta o registro antes de commit/push."""
    REPO = "motor-universal"

    def eng(self, db, repo=REPO, branch="motor/work"):
        from motor.engine import Engine
        e = Engine.__new__(Engine)
        e.db, e.cfg = db, {"authz_repo": repo, "branch": branch}
        return e

    def pend(self, db):
        return db.rows("SELECT id FROM approvals WHERE state='pending' AND kind='dev_bundle'")

    def test_blocked_until_approved_then_reused_without_new_requests(self):
        db = Db(":memory:"); e = self.eng(db); t = {"id": 1}
        self.assertFalse(e._authorized("push", t))
        self.assertFalse(e._authorized("commit", t))
        pend = self.pend(db)
        self.assertEqual(len(pend), 1)                       # um único pedido, deduplicado
        issues.approve(db, pend[0]["id"], by="lucas-painel")
        for _ in range(3):
            self.assertTrue(e._authorized("push", t)); self.assertTrue(e._authorized("commit", t))
        self.assertEqual(self.pend(db), [])                  # nenhum pedido novo

    def test_out_of_scope_branch_blocked(self):
        db = Db(":memory:"); issues.approve(db, authz.request_bundle(db, sorted(authz.DEV_OPS), self.REPO, ["motor/work"]))
        self.assertFalse(self.eng(db, branch="main")._authorized("push", {"id": 1}))

    def test_revocation_is_immediate_and_expiry_after_seven_days(self):
        db = Db(":memory:"); issues.approve(db, authz.request_bundle(db, sorted(authz.DEV_OPS), self.REPO, ["motor/work"]))
        e = self.eng(db); self.assertTrue(e._authorized("push", {"id": 1}))
        authz.revoke(db, authz.find(db, "dev:push", f"{self.REPO}@motor/work")["id"])
        self.assertFalse(e._authorized("push", {"id": 1}))
        self.assertIsNone(authz.find(db, "dev:commit", f"{self.REPO}@motor/work", now=time.time() + 8 * 86400))

    def test_production_not_covered_by_dev_bundle(self):
        db = Db(":memory:"); issues.approve(db, authz.request_bundle(db, sorted(authz.DEV_OPS), self.REPO, ["motor/work"]))
        self.assertIsNone(authz.permits(db, "release_producao", self.REPO, "motor/work"))
        self.assertIsNone(authz.find(db, "release_producao", f"{self.REPO}@motor/work"))

    def test_persists_across_restart(self):
        import os, tempfile
        d = tempfile.mkdtemp(); path = os.path.join(d, "m.db")
        db = Db(path); issues.approve(db, authz.request_bundle(db, sorted(authz.DEV_OPS), self.REPO, ["motor/work"])); db.close()
        db2 = Db(path)
        self.assertTrue(self.eng(db2)._authorized("push", {"id": 1}))
        db2.close()

    def test_gate_off_when_not_configured(self):
        from motor.engine import Engine
        e = Engine.__new__(Engine); e.db, e.cfg = Db(":memory:"), {}
        self.assertTrue(e._authorized("push", {"id": 1}))


class DashboardAuthzTests(unittest.TestCase):
    def test_snapshot_lists_only_valid_authorizations(self):
        from motor import dashboard
        db = Db(":memory:")
        issues.approve(db, authz.request_bundle(db, ["push", "testes"], "r", ["b"]))
        authz.grant(db, "permissao", "x", ttl=-1)               # expirada
        k = authz.grant(db, "permissao", "y"); authz.revoke(db, k)  # revogada
        snap = dashboard.snapshot(db, {})
        scopes = sorted(a["scope"] for a in snap["autorizacoes_vigentes"])
        self.assertEqual(scopes, ["r@b", "r@b"])
        self.assertTrue(all(a["expira_em_dias"] > 6.9 for a in snap["autorizacoes_vigentes"]))
