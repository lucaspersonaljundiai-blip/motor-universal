import http.client, unittest
from motor import dashboard
from motor.db import Db


class PanelUx(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:")
        self.srv = dashboard.make_server(self.db, {}, port=0, max_fail=3)
        dashboard.serve_background(self.srv)
        self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown)

    def get(self, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        c.request("GET", path, headers=headers or {}); r = c.getresponse()
        return r.status, r.read().decode()

    def test_favicon_does_not_count_as_failure(self):
        for _ in range(10):
            self.assertEqual(self.get("/favicon.ico")[0], 204)
        self.assertEqual(self.get("/api/status", {"X-Motor-Token": self.srv.token})[0], 200)

    def test_reload_without_token_explains_and_still_counts(self):
        code, body = self.get("/")
        self.assertEqual(code, 401); self.assertIn("endereço completo", body); self.assertNotIn(self.srv.token, body)
        self.get("/"); self.get("/")
        code, body = self.get("/")
        self.assertEqual(code, 429); self.assertIn("aguarde", body)

    def test_page_handles_wrong_admin_token_and_keeps_buttons_stable(self):
        for piece in ("if(r.status===401)A=''", "if(now===seen)return", "bloqueado temporariamente", "role=alert"):
            self.assertIn(piece, dashboard.PAGE)
