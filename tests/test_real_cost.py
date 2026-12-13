import json, os, tempfile, unittest
from unittest import mock

from motor import adapters
from motor.resources import Budget
from tests.helpers import Env, PY

# formato conferido em 13/12 com o Claude Code 2.1.346 (chaves type, is_error, result, total_cost_usd)
OK = {"type": "result", "subtype": "success", "is_error": False, "result": "VEREDITO: APROVADO\nok", "total_cost_usd": 0.25}


class RealCostTests(unittest.TestCase):
    def cli(self, payload, flags=("--output-format", "json"), code=0):
        script = os.path.join(tempfile.mkdtemp(), "cli.py")
        text = payload if isinstance(payload, str) else json.dumps(payload)
        open(script, "w", encoding="utf-8").write(f"import sys\nprint({text!r})\nprint('aviso', file=sys.stderr)\nsys.exit({code})\n")
        return adapters.CommandAdapter("x", [PY, script, *flags], {}).run("p", os.getcwd(), timeout=60)

    def test_cost_is_read_and_only_the_answer_is_returned(self):
        r = self.cli(OK)
        self.assertEqual((r.ok, r.cost, r.stdout), (True, 0.25, "VEREDITO: APROVADO\nok"))
        self.assertIn("aviso", r.output); self.assertNotIn("total_cost_usd", r.output)

    def test_provider_error_is_not_success_and_still_costs(self):
        r = self.cli({**OK, "is_error": True, "result": "limit reached"})
        self.assertEqual((r.ok, r.cost), (False, 0.25))

    def test_other_formats_stay_untouched_and_cost_nothing(self):
        for payload, flags in (("texto comum", ("--output-format", "json")), ([1], ("--output-format", "json")), (OK, ())):
            r = self.cli(payload, flags)
            self.assertEqual(r.cost, 0.0); self.assertEqual(r.stdout, r.output.replace("aviso\n", ""))

    def test_recorded_cost_reaches_the_spending_limit(self):
        e = Env(); self.addCleanup(e.cleanup)
        b = Budget(e.db, {"max_cost": 0.4})
        for _ in range(2):
            r = self.cli(OK); b.record(None, "x", r.cost, r.seconds)
        self.assertIn("limite de custo", b.check())

    def test_detected_claude_asks_for_json_in_both_modes(self):
        with mock.patch("shutil.which", return_value="claude"), mock.patch.dict(os.environ, {"LOCALAPPDATA": tempfile.mkdtemp()}):
            c = next(a for a in adapters.detect_installed() if a["name"] == "claude-code")
        for argv in (c["argv"], c["audit_argv"]):
            self.assertIn(("--output-format", "json"), list(zip(argv, argv[1:])))


if __name__ == "__main__":
    unittest.main()
