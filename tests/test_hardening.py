import base64, json, os, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request

from motor import credentials, dashboard, issues, policy, sandbox, watchdog
from motor.db import Db
from tests.helpers import Env, PY

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY = os.path.join(ROOT, "docs", "permissions.proposed.json")


@unittest.skipUnless(os.name == "nt", "calibrado para Windows")
class PidReuse(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:"); self.db.insert("missions", title="m", text="", created=0)
        self.tid = self.db.insert("tasks", mission_id=1, key="A", title="a", updated=0)
        watchdog.acquire(self.db, self.tid, "morto", ttl=-5)
        self.p = subprocess.Popen([PY, "-c", "import time;time.sleep(120)"])
        self.addCleanup(lambda: subprocess.run(["taskkill", "/PID", str(self.p.pid), "/F"], capture_output=True))
        time.sleep(0.5)

    def test_unrelated_process_with_reused_pid_is_not_killed(self):
        self.db.set_ctl(f"pid:{self.tid}", f"{self.p.pid}:12345")              # identidade registrada não confere
        watchdog.recover(self.db)
        self.assertIsNone(self.p.poll(), "processo alheio foi morto!")
        self.assertTrue(self.db.rows("SELECT * FROM events WHERE kind='orphan_pid_reused'"))
        self.assertFalse(self.db.rows("SELECT * FROM events WHERE kind='orphan_killed'"))

    def test_same_identity_is_killed(self):
        self.db.set_ctl(f"pid:{self.tid}", f"{self.p.pid}:{sandbox.proc_ctime(self.p.pid)}")
        watchdog.recover(self.db); self.p.wait(timeout=15)
        self.assertTrue(self.db.rows("SELECT * FROM events WHERE kind='orphan_killed'"))

    def test_legacy_pid_without_identity_is_not_killed(self):
        self.db.set_ctl(f"pid:{self.tid}", str(self.p.pid)); watchdog.recover(self.db)
        self.assertIsNone(self.p.poll())

    def test_ctime_is_stable_and_none_for_dead_pid(self):
        self.assertEqual(sandbox.proc_ctime(self.p.pid), sandbox.proc_ctime(self.p.pid))
        self.assertIsNone(sandbox.proc_ctime(2 ** 22 + 7))


@unittest.skipUnless(os.name == "nt", "DPAPI é Windows")
class DpapiCredentials(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(); self.old = os.environ.get("MOTOR_HOME"); os.environ["MOTOR_HOME"] = self.home
        self.addCleanup(lambda: os.environ.__setitem__("MOTOR_HOME", self.old) if self.old else os.environ.pop("MOTOR_HOME", None))

    def test_roundtrip_and_no_plaintext_on_disk(self):
        fake = "valor-de-teste-" + "z9" * 8
        credentials.put("K_TESTE", fake)
        self.assertEqual(credentials.get("K_TESTE"), fake)
        raw = open(os.path.join(self.home, "credentials.json"), encoding="utf-8").read()
        self.assertNotIn(fake, raw); self.assertIn("dpapi:", raw)

    def test_tampered_blob_returns_none_not_garbage(self):
        credentials.put("K2", "abc123def456")
        p = os.path.join(self.home, "credentials.json"); d = json.load(open(p))
        blob = bytearray(base64.b64decode(d["K2"][6:])); blob[-5] ^= 0xFF
        d["K2"] = "dpapi:" + base64.b64encode(bytes(blob)).decode(); json.dump(d, open(p, "w"))
        self.assertIsNone(credentials.get("K2"))

    def test_legacy_plaintext_still_readable_and_env_wins(self):
        json.dump({"OLD": "legado-123456"}, open(os.path.join(self.home, "credentials.json"), "w"))
        self.assertEqual(credentials.get("OLD"), "legado-123456")
        os.environ["OLD"] = "do-ambiente"
        try: self.assertEqual(credentials.get("OLD"), "do-ambiente")
        finally: os.environ.pop("OLD")

    def test_missing_is_none_and_store_outside_repo(self):
        self.assertIsNone(credentials.get("NAO_EXISTE_XYZ")); self.assertFalse(credentials.inside_repo(ROOT))


class PanelApprovals(unittest.TestCase):
    def setUp(self):
        self.e = Env(vcs=False); self.addCleanup(self.e.cleanup)
        self.srv = dashboard.make_server(self.e.db, {}, port=0, policy_path=POLICY); dashboard.serve_background(self.srv)
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"; self.tok = self.srv.token

    def post(self, path, token=None, **q):
        qs = "&".join(f"{k}={v}" for k, v in q.items())
        try:
            r = urllib.request.urlopen(urllib.request.Request(f"{self.base}{path}?{qs}", method="POST", headers={"X-Motor-Admin": token or self.srv.admin_token}))
            return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_approve_reject_and_edge_cases(self):
        a = issues.request_human(self.e.db, "permissao", "pedido A", "x"); b = issues.request_human(self.e.db, "download", "pedido B", "y")
        self.assertEqual(self.post("/api/approve", id=a)[1]["estado"], "approved:lucas-painel")
        s, d = self.post("/api/approve", id=a); self.assertTrue(d["ja_decidido"])
        self.assertEqual(self.post("/api/reject", id=b)[1]["estado"], "rejected:lucas-painel")
        self.assertEqual(self.post("/api/approve", id=b)[1]["estado"], "rejected:lucas-painel")     # decisão final não é revertida
        self.assertEqual(self.post("/api/approve", token="errado", id=a)[0], 401)
        self.assertEqual(self.post("/api/approve", id="abc")[0], 400); self.assertEqual(self.post("/api/approve", id=9999)[0], 404)

    def test_policy_approval_requires_exact_hash_of_file(self):
        self.assertEqual(self.post("/api/approve-policy", sha256="0" * 64)[0], 400)
        self.assertEqual(self.post("/api/approve-policy", sha256="")[0], 400)
        self.assertIsNone(self.e.db.get_ctl("policy_approved_sha"))
        self.assertEqual(self.post("/api/approve-policy", sha256=policy.file_sha(POLICY).upper())[0], 200)     # maiúsc./minúsc. indiferente
        self.assertEqual(policy.status(self.e.db, POLICY), "aprovada")

    def test_policy_approval_unavailable_without_policy_path(self):
        srv = dashboard.make_server(self.e.db, {}, port=0); dashboard.serve_background(srv); self.addCleanup(srv.shutdown)
        r = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/approve-policy?sha256=" + "a" * 64, method="POST", headers={"X-Motor-Admin": srv.admin_token})
        with self.assertRaises(urllib.error.HTTPError) as c: urllib.request.urlopen(r)
        self.assertEqual(c.exception.code, 400)

    def test_page_renders_pending_with_textcontent_not_innerhtml(self):
        self.assertIn("textContent", dashboard.PAGE); self.assertNotIn("innerHTML", dashboard.PAGE)
        issues.request_human(self.e.db, "permissao", "<script>alert(1)</script>", "x")
        d = json.load(urllib.request.urlopen(urllib.request.Request(f"{self.base}/api/status", headers={"X-Motor-Token": self.tok})))
        self.assertTrue(d["autorizacoes_pendentes"])

    def test_engine_unblocks_after_panel_approval_and_blocks_visibly_after_rejection(self):
        e = self.e
        e.mission([e.task("A"), e.task("B")])
        for tid in (1, 2):
            aid = issues.request_human(e.db, "permissao", f"pedido tarefa {tid}", "x")
            e.db.update("tasks", tid, state="blocked_human"); e.db.set_ctl(f"human:{tid}", str(aid))
        self.post("/api/approve", id=1); self.post("/api/reject", id=2)
        eng = e.engine([e.agent("ex", "writer.py", "ok")])
        eng._unblock_human()
        st = lambda i: e.db.one("SELECT state FROM tasks WHERE id=?", (i,))["state"]
        self.assertEqual(st(1), "ready"); self.assertEqual(st(2), "blocked")
        self.assertTrue(e.db.rows("SELECT * FROM issues WHERE fingerprint='rejeitado-2'"))


if __name__ == "__main__":
    unittest.main()


class PanelAuthLayers(unittest.TestCase):
    def setUp(self):
        self.e = Env(vcs=False); self.addCleanup(self.e.cleanup)
        self.now = [1000.0]
        self.srv = dashboard.make_server(self.e.db, {}, port=0, clock=lambda: self.now[0], ttl=3600, max_fail=4, lock_s=60)
        dashboard.serve_background(self.srv); self.addCleanup(self.srv.shutdown)
        self.port = self.srv.server_address[1]; self.base = f"http://127.0.0.1:{self.port}"

    def req(self, path, method="GET", headers=None, host=None):
        h = dict(headers or {})
        if host: h["Host"] = host
        try:
            r = urllib.request.urlopen(urllib.request.Request(self.base + path, method=method, headers=h)); return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def test_read_token_cannot_perform_actions_and_admin_token_cannot_be_in_url(self):
        self.assertEqual(self.req("/api/pause", "POST", {"X-Motor-Admin": self.srv.token})[0], 401)         # token de leitura não vale
        self.assertEqual(self.req(f"/api/pause?token={self.srv.admin_token}", "POST")[0], 401)               # nem na URL
        self.assertEqual(self.req("/api/pause", "POST", {"X-Motor-Token": self.srv.token})[0], 401)
        self.assertIsNone(self.e.db.get_ctl("paused"))
        self.assertEqual(self.req("/api/pause", "POST", {"X-Motor-Admin": self.srv.admin_token})[0], 200)
        self.assertEqual(self.e.db.get_ctl("paused"), "1")

    def test_status_only_via_header_query_token_only_opens_the_page(self):
        self.assertEqual(self.req(f"/api/status?token={self.srv.token}")[0], 401)
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": self.srv.token})[0], 200)
        c, body, h = self.req(f"/?token={self.srv.token}")
        self.assertEqual(c, 200); self.assertIn("nonce-", h["Content-Security-Policy"]); self.assertEqual(h["Cache-Control"], "no-store")
        self.assertNotIn(b'onclick="', body); self.assertIn(b'nonce="', body)

    def test_foreign_host_header_rejected_dns_rebinding(self):
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": self.srv.token}, host="evil.example.com")[0], 403)
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": self.srv.token}, host=f"localhost:{self.port}")[0], 200)

    def test_cross_origin_action_rejected_csrf(self):
        hd = {"X-Motor-Admin": self.srv.admin_token, "Origin": "http://evil.example.com"}
        self.assertEqual(self.req("/api/pause", "POST", hd)[0], 403); self.assertIsNone(self.e.db.get_ctl("paused"))
        hd["Origin"] = f"http://127.0.0.1:{self.port}"; self.assertEqual(self.req("/api/pause", "POST", hd)[0], 200)

    def test_lockout_after_failures_blocks_even_correct_token_then_expires(self):
        for _ in range(3): self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": "errado"})[0], 401)
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": "errado"})[0], 401)
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": self.srv.token})[0], 429)
        self.now[0] += 61
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": self.srv.token})[0], 200)
        self.assertTrue(self.e.db.rows("SELECT * FROM events WHERE kind='panel_auth_fail'"))

    def test_session_expires_after_ttl(self):
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": self.srv.token})[0], 200)
        self.now[0] += 3601
        self.assertEqual(self.req("/api/status", headers={"X-Motor-Token": self.srv.token})[0], 401)

    def test_tokens_are_distinct_and_not_logged_in_events(self):
        self.assertNotEqual(self.srv.token, self.srv.admin_token)
        self.req("/api/status", headers={"X-Motor-Token": "x" * 20})
        blob = json.dumps(self.e.db.rows("SELECT * FROM events"), default=str)
        self.assertNotIn(self.srv.token, blob); self.assertNotIn(self.srv.admin_token, blob); self.assertNotIn("x" * 20, blob)
