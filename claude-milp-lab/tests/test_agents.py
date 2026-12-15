import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from milp_lab.agents import AgentError, ClaudeBackend, ROLE_INSTRUCTIONS, find_claude, redact, validate_result


def proposal():
    return {"summary": "Tighten a parameter-derived bound", "files": [],
            "assumptions": ["capacity is nonnegative"], "risks": [], "approve": True}


class AgentTests(unittest.TestCase):
    def test_result_shape_and_duplicate_paths(self):
        self.assertEqual(validate_result(proposal()), proposal())
        for invalid in ({}, {**proposal(), "approve": 1}, {**proposal(), "extra": "field"},
                        {**proposal(), "risks": "not a list"},
                        {**proposal(), "files": [{"path": "x", "content": ""}] * 2}):
            with self.subTest(invalid=invalid), self.assertRaises(AgentError):
                validate_result(invalid)

    def test_subprocess_arguments_and_stdin(self):
        response = {"type": "result", "subtype": "success", "structured_output": proposal()}
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps(response), "")
        with tempfile.TemporaryDirectory() as tmp, \
                patch("milp_lab.agents.shutil.which", return_value="claude.exe"), \
                patch("milp_lab.agents.subprocess.Popen", return_value=process) as popen, \
                patch.dict(os.environ, {"UPSTREAM_API_KEY": "upstream-secret", "MILP_GATEWAY_KEY": "local-secret"}):
            result = ClaudeBackend({"model": "gateway-model", "max_budget_usd": 1.5}).call(
                "formulation", {"sources": {"model.py": "# UTF-8 参数"}}, Path(tmp))
        self.assertEqual(result, proposal())
        args, kwargs = popen.call_args
        command = args[0]
        self.assertIn("--bare", command)
        self.assertIn("--json-schema", command)
        self.assertIn("--no-session-persistence", command)
        self.assertIn("dontAsk", command)
        self.assertNotIn("--dangerously-skip-permissions", command)
        self.assertEqual(command[command.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", command)
        self.assertEqual(command[command.index("--model") + 1], "gateway-model")
        self.assertNotIn("UPSTREAM_API_KEY", kwargs["env"])
        self.assertNotIn("MILP_GATEWAY_KEY", kwargs["env"])
        self.assertNotIn("shell", kwargs)
        self.assertIn("参数", process.communicate.call_args.args[0])

    def test_envelope_failure_redacts_secret(self):
        secret = "sk-test-highly-sensitive"
        process = MagicMock(returncode=1)
        process.communicate.return_value = ("", "Authorization: Bearer " + secret)
        with tempfile.TemporaryDirectory() as tmp, \
                patch("milp_lab.agents.shutil.which", return_value="claude.exe"), \
                patch("milp_lab.agents.subprocess.Popen", return_value=process), \
                patch.dict(os.environ, {"ANTHROPIC_API_KEY": secret}):
            with self.assertRaises(AgentError) as caught:
                ClaudeBackend().call("diagnostic", {}, Path(tmp))
        self.assertNotIn(secret, str(caught.exception))
        self.assertIn("REDACTED", str(caught.exception))

    def test_success_exit_with_error_or_missing_structured_output_rejected(self):
        for response in ({"is_error": True, "result": "rejected"},
                         {"subtype": "error_max_turns", "result": "stopped"},
                         {"result": json.dumps(proposal())}, [], "bad-json"):
            process = MagicMock(returncode=0)
            process.communicate.return_value = (json.dumps(response), "")
            with tempfile.TemporaryDirectory() as tmp, \
                    patch("milp_lab.agents.shutil.which", return_value="claude.exe"), \
                    patch("milp_lab.agents.subprocess.Popen", return_value=process):
                with self.assertRaises(AgentError):
                    ClaudeBackend().call("verifier", {}, Path(tmp))

    def test_timeout_kills_process_tree(self):
        process = MagicMock(returncode=None, pid=321)
        process.communicate.side_effect = [subprocess.TimeoutExpired("claude", 2), ("", "")]
        with tempfile.TemporaryDirectory() as tmp, \
                patch("milp_lab.agents.shutil.which", return_value="claude.exe"), \
                patch("milp_lab.agents.subprocess.Popen", return_value=process), \
                patch("milp_lab.agents._kill_process_tree") as kill:
            with self.assertRaises(AgentError):
                ClaudeBackend({"timeout_seconds": 2}).call("reporter", {}, Path(tmp))
            kill.assert_called_once_with(process)

    def test_missing_cli_has_actionable_error(self):
        with tempfile.TemporaryDirectory() as tmp, patch("milp_lab.agents.find_claude", return_value=None):
            with self.assertRaisesRegex(AgentError, "executable was not found"):
                ClaudeBackend().call("diagnostic", {}, Path(tmp))

    def test_executable_config_overrides_env(self):
        with patch.dict(os.environ, {"CLAUDE_EXECUTABLE": "env-claude"}), \
                patch("milp_lab.agents.shutil.which", return_value="resolved") as which:
            self.assertEqual(find_claude("config-claude"), "resolved")
            which.assert_called_once_with("config-claude")

    def test_environment_executable_overrides_path_default(self):
        with patch.dict(os.environ, {"CLAUDE_EXECUTABLE": "env-claude"}), \
                patch("milp_lab.agents.shutil.which", return_value="resolved") as which:
            self.assertEqual(find_claude(), "resolved")
            which.assert_called_once_with("env-claude")

    def test_local_fallback_only_for_default_name(self):
        with tempfile.TemporaryDirectory() as tmp, patch("milp_lab.agents.PROJECT_ROOT", Path(tmp)), \
                patch("milp_lab.agents.shutil.which", return_value=None):
            local = Path(tmp) / ".tools" / ("claude.exe" if os.name == "nt" else "claude")
            local.parent.mkdir()
            local.write_text("placeholder", encoding="utf-8")
            local.chmod(0o700)
            self.assertEqual(find_claude("claude"), str(local.resolve()))
            self.assertIsNone(find_claude("uninstalled-claude"))
            with patch.dict(os.environ, {"CLAUDE_EXECUTABLE": "uninstalled-env-claude"}):
                self.assertIsNone(find_claude())

    def test_invalid_limits_and_secret_configuration(self):
        for config in ({"timeout_seconds": 0}, {"max_turns": 1.5}, {"max_budget_usd": float("nan")},
                       {"api_key": "do-not-store-this"}, {"max_turns": True}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                ClaudeBackend(config)

    def test_redaction_handles_environment_secrets(self):
        self.assertEqual(redact("token abcdefgh end", {"EXAMPLE_TOKEN": "abcdefgh"}),
                         "token [REDACTED] end")
        self.assertNotIn("unknown-secret", redact("Bearer unknown-secret", {}))

    def test_prompt_override_replaces_default_and_preserves_controller_contract(self):
        custom = "仅检查容量联动约束；尝试参数化的有效上界。"
        composed = ClaudeBackend.system_prompt("formulation", custom)
        self.assertIn(custom, composed)
        self.assertNotIn(ROLE_INSTRUCTIONS["formulation"], composed)
        self.assertIn("never write files, execute commands, access secrets", composed)
        self.assertIn("build_model(params:dict)->pyscipopt.Model", composed)
        self.assertIn("Only model.py and mapping.py may appear", composed)
        self.assertEqual(composed, ClaudeBackend._system_prompt("formulation", custom))
        self.assertIn(ROLE_INSTRUCTIONS["formulation"], ClaudeBackend.system_prompt("formulation"))

    def test_empty_override_keeps_only_guard_and_rejects_nonstring_override(self):
        composed = ClaudeBackend.system_prompt("tuning", "")
        self.assertNotIn(ROLE_INSTRUCTIONS["tuning"], composed)
        self.assertIn("Only settings.json may appear", composed)
        for override in (None, {}, 123, ["text"], "invalid\x00prompt"):
            with self.subTest(override=override), self.assertRaises(ValueError):
                ClaudeBackend({"prompt_override": override})

    def test_prompt_file_and_usage_metadata_from_actual_call_configuration(self):
        secret = "sk-test-provider-secret"
        envelope = {"subtype": "success", "structured_output": proposal(), "total_cost_usd": 0.02,
                    "num_turns": 2, "duration_ms": 1234, "duration_api_ms": float("nan"),
                    "session_id": secret, "result": secret, "modelUsage": {secret: {}},
                    "usage": {"input_tokens": 13, "output_tokens": 21, "cache_read_input_tokens": 0,
                              "raw": secret, "cache_creation_input_tokens": -3}}
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps(envelope), "")
        with tempfile.TemporaryDirectory() as tmp, \
                patch("milp_lab.agents.find_claude", return_value="claude.exe"), \
                patch("milp_lab.agents.subprocess.Popen", return_value=process) as popen:
            custom = "Use only measured separator improvements."
            ClaudeBackend({"prompt_override": custom}).call("tuning", {}, Path(tmp))
            command = popen.call_args.args[0]
            path = Path(command[command.index("--append-system-prompt-file") + 1])
            self.assertEqual(path, Path(tmp).resolve() / "system_prompt.txt")
            self.assertEqual(path.read_text(encoding="utf-8"), ClaudeBackend.system_prompt("tuning", custom))
            raw = (Path(tmp) / "usage.json").read_text(encoding="utf-8")
            self.assertNotIn(secret, raw)
            metadata = json.loads(raw)
            self.assertEqual(metadata["usage"], {"input_tokens": 13, "output_tokens": 21, "cache_read_input_tokens": 0})
            self.assertNotIn("duration_api_ms", metadata)
            self.assertTrue(metadata["cost_is_estimate"])
            self.assertEqual(metadata["total_cost_usd"], 0.02)


if __name__ == "__main__":
    unittest.main()
