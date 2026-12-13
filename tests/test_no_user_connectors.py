import os, tempfile, unittest
from unittest import mock

from motor import adapters


class NoUserConnectorsTests(unittest.TestCase):
    def ran(self, argv, mode="exec", audit=None):
        a = adapters.CommandAdapter("x", argv, {}, "", audit)
        with mock.patch.object(adapters, "run_monitored", return_value=adapters.Result(True, "", stdout="")) as run, \
             mock.patch("shutil.which", side_effect=lambda p: p):
            a.run("oi", ".", mode=mode)
        return run.call_args.args[0]

    def test_codex_never_loads_the_personal_config_with_its_connectors(self):
        base = ["C:/x/codex.exe", "exec", "--ephemeral"]
        for mode, sandbox in (("exec", "workspace-write"), ("audit", "read-only")):
            argv = self.ran([*base, "-s", "workspace-write", "-"], mode, [*base, "-s", "read-only", "-"])
            self.assertEqual(argv[1:3], ["exec", "--ignore-user-config"])
            self.assertIn(sandbox, argv)
        self.assertEqual(self.ran(["codex.cmd", "exec", "--ignore-user-config", "-"]).count("--ignore-user-config"), 1)

    def test_codex_keeps_only_the_windows_sandbox_choice(self):
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "config.toml"), "w", encoding="utf-8") as fh:
            fh.write('[windows]\nsandbox = "elevated"\n[mcp_servers.alheio]\ncommand = "x"\n')
        with mock.patch.dict(os.environ, {"CODEX_HOME": home}):
            argv = self.ran(["codex.exe", "exec", "-"])
        self.assertEqual(argv, ["codex.exe", "exec", "--ignore-user-config", "-c", 'windows.sandbox="elevated"', "-"])
        with mock.patch.dict(os.environ, {"CODEX_HOME": tempfile.mkdtemp()}):
            self.assertNotIn("-c", self.ran(["codex.exe", "exec", "-"]))

    def test_claude_never_loads_personal_mcp_servers(self):
        argv = self.ran(["C:/x/claude.exe", "-p", "--disallowedTools", "Bash"])
        self.assertEqual(argv[-1], "--strict-mcp-config")
        self.assertNotIn("--mcp-config", argv)

    def test_other_programs_are_not_touched(self):
        self.assertEqual(self.ran(["python", "agent.py", "exec"]), ["python", "agent.py", "exec"])


if __name__ == "__main__":
    unittest.main()
