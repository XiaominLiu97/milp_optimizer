import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from milp_lab.agents import AgentError, ClaudeBackend


WARNING = '[claude-code:unrecognized_model] {"model":"kimi-example","query_source":"sdk"}'


class CliErrorFeedbackTests(unittest.TestCase):
    def failure(self, stdout, stderr, env=None):
        process = MagicMock(returncode=1)
        process.communicate.return_value = (stdout, stderr)
        with tempfile.TemporaryDirectory() as tmp, patch("milp_lab.agents.find_claude", return_value="claude"), \
                patch("milp_lab.agents.subprocess.Popen", return_value=process), patch.dict(os.environ, env or {}):
            with self.assertRaises(AgentError) as caught:
                ClaudeBackend().call("formulation", {}, Path(tmp))
            artifacts = {file.name: file.read_text() for file in Path(tmp).glob("*.json")}
        return str(caught.exception), artifacts

    def test_structured_gateway_timeout_overrides_harmless_stderr_warning(self):
        envelope = {"type": "result", "subtype": "error_during_execution", "is_error": True,
                    "result": "API Error: 504 Upstream connection failed or timed out",
                    "usage": {"input_tokens": 12, "output_tokens": 0}, "num_turns": 1}
        detail, artifacts = self.failure(json.dumps(envelope), WARNING)
        self.assertIn("504", detail)
        self.assertIn("timed out", detail)
        self.assertNotIn("unrecognized_model", detail)
        self.assertEqual(json.loads(artifacts["usage.json"])["usage"]["input_tokens"], 12)
        self.assertEqual(json.loads(artifacts["call_status.json"])["state"], "failed")

    def test_errors_field_and_subtype_fallback_are_read_without_dumping_other_fields(self):
        for extra, expected in (({"errors": ["API Error: 504 fixture"]}, "504"),
                                ({"errors": [{"message": "API Error: 429 fixture", "request": "PRIVATE_PROMPT"}]}, "429"),
                                ({}, "error_max_turns")):
            envelope = {"is_error": True, "subtype": "error_max_turns", "prompt": "PRIVATE_PROMPT", **extra}
            detail, _ = self.failure(json.dumps(envelope), WARNING)
            self.assertIn(expected, detail)
            self.assertNotIn("PRIVATE_PROMPT", detail)
            self.assertNotIn("unrecognized_model", detail)

    def test_malformed_stdout_uses_stderr_and_never_raw_stdout(self):
        detail, _ = self.failure("malformed response containing PRIVATE_PROMPT", "connection refused")
        self.assertIn("connection refused", detail)
        self.assertNotIn("PRIVATE_PROMPT", detail)
        detail, _ = self.failure("malformed response containing PRIVATE_PROMPT", "")
        self.assertIn("No structured CLI error", detail)
        self.assertNotIn("PRIVATE_PROMPT", detail)

    def test_nonerror_json_on_failed_exit_is_not_dumped(self):
        detail, _ = self.failure(json.dumps({"subtype": "success", "result": "PRIVATE_PROPOSAL"}), "process failed")
        self.assertIn("process failed", detail)
        self.assertNotIn("PRIVATE_PROPOSAL", detail)

    def test_error_detail_is_redacted_and_bounded_before_history(self):
        secret = "sk-private-cli-error-credential"
        envelope = {"is_error": True, "result": "HTTP 504 Bearer " + secret + "\n" + "x" * 10000,
                    "session_id": secret, "usage": {"input_tokens": 1, "raw": secret}}
        detail, artifacts = self.failure(json.dumps(envelope), WARNING, {"ANTHROPIC_API_KEY": secret})
        self.assertIn("504", detail)
        self.assertIn("REDACTED", detail)
        self.assertNotIn(secret, detail + json.dumps(artifacts))
        self.assertLess(len(detail), 3100)


if __name__ == "__main__":
    unittest.main()
