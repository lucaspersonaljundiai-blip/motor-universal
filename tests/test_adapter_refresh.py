import os, tempfile, unittest
from motor.adapters import CommandAdapter, refreshed_path


class Refresh(unittest.TestCase):
    def make(self, *parts):
        p = os.path.join(self.root, *parts); os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").close(); os.chmod(p, 0o755); return p

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.name = "ag.exe" if os.name == "nt" else "ag"

    def test_app_update_is_found_and_args_are_kept(self):
        old = os.path.join(self.root, "bin", "0c5c13f43ecf19fd", self.name)
        new = self.make("bin", "687af9035ca1144a", self.name)
        a = CommandAdapter("codex", [old, "exec", "-s", "workspace-write"], {}, audit_argv=[old, "-s", "read-only"])
        self.assertTrue(a.available())
        self.assertEqual(a.argv, [new, "exec", "-s", "workspace-write"])
        self.assertEqual(a.audit_argv, [new, "-s", "read-only"])
        self.assertIn("atualizou", a.describe()["aviso"])

    def test_never_jumps_to_an_unrelated_folder(self):
        self.make("bin", "malicioso", self.name)
        self.assertIsNone(refreshed_path(os.path.join(self.root, "bin", "0c5c13f43ecf19fd", self.name)))
        self.assertIsNone(refreshed_path(os.path.join(self.root, "semversao", self.name)))
