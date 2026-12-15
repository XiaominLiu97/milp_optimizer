from contextlib import nullcontext, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from milp_lab.agents import ClaudeBackend
from milp_lab.launcher import main, parse_bootstrap


RESULT = {"summary": "fixture", "files": [], "assumptions": [], "risks": [], "approve": True}
PROFILE = {"base_url": "https://example.invalid/v1", "model": "fixture-model"}


def bootstrap(profile):
    return io.BytesIO((json.dumps({"profile": profile, "api_key": "unit-test-only-private-key"}) + "\n").encode())


class TimeoutBudgetTests(unittest.TestCase):
    def test_request_timeout_profile_validation(self):
        for value in (0, -1, 601, True, "300", None, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "request_timeout_seconds"):
                parse_bootstrap(bootstrap({**PROFILE, "request_timeout_seconds": value}))
        for value in (0.5, 120, 300, 600):
            profile, _ = parse_bootstrap(bootstrap({**PROFILE, "request_timeout_seconds": value}))
            self.assertEqual(profile["request_timeout_seconds"], value)

    def test_launcher_passes_default_and_explicit_budget_to_bridge(self):
        for value, expected in ((None, 120), (300, 300), (600, 600)):
            profile = {**PROFILE, **({"request_timeout_seconds": value} if value is not None else {})}
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp, \
                    patch("sys.stdin", SimpleNamespace(buffer=bootstrap(profile))), \
                    patch("milp_lab.launcher.make_bridge", return_value=SimpleNamespace(server_port=1234)) as create, \
                    patch("milp_lab.launcher.running_server", return_value=nullcontext()), \
                    patch("milp_lab.launcher.smoke", return_value={"smoke_ok": True}), redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--root", tmp, "smoke"]), 0)
                self.assertEqual(create.call_args.kwargs["timeout"], expected)

    def test_api_budget_tracks_overall_timeout_instead_of_old_125_second_cap(self):
        for timeout, expected in ((2, 1000), (180, 179000), (360, 359000), (7200, 600000)):
            process = MagicMock(returncode=0)
            process.communicate.return_value = (json.dumps({"structured_output": RESULT}), "")
            with self.subTest(timeout=timeout), tempfile.TemporaryDirectory() as tmp, \
                    patch("milp_lab.agents.find_claude", return_value="claude"), \
                    patch("milp_lab.agents.subprocess.Popen", return_value=process) as popen:
                ClaudeBackend({"timeout_seconds": timeout}).call("formulation", {}, Path(tmp))
                self.assertEqual(popen.call_args.kwargs["env"]["API_TIMEOUT_MS"], str(expected))
                self.assertEqual(popen.call_args.kwargs["env"]["CLAUDE_CODE_MAX_RETRIES"], "0")
                self.assertEqual(process.communicate.call_args.kwargs["timeout"], timeout)
                status = json.loads(Path(tmp, "call_status.json").read_text())
                self.assertEqual(status["api_timeout_ms"], expected)
                self.assertEqual(status["timeout_seconds"], timeout)


if __name__ == "__main__":
    unittest.main()
