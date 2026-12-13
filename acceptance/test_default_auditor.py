"""Achado 3: sem configuracao local, o auditor padrao e somente leitura."""
import unittest

from motor import adapters


class DefaultAuditorIsReadOnlyTests(unittest.TestCase):
    def audit_argv(self, name):
        a = {x.name: x for x in adapters.default_registry()}[name]
        self.assertTrue(a.audit_argv, f"{name} sem comando proprio de auditoria")
        return a.audit_argv

    def test_claude(self):
        argv = self.audit_argv("claude-code")
        self.assertNotIn("acceptEdits", argv)
        self.assertIn(("--permission-mode", "plan"), list(zip(argv, argv[1:])))

    def test_codex(self):
        argv = self.audit_argv("codex")
        self.assertIn(("-s", "read-only"), list(zip(argv, argv[1:])))


if __name__ == "__main__":
    unittest.main()
