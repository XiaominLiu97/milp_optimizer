from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from milp_lab.agents import AgentError, AgentTimeoutError, ClaudeBackend, ROLE_OUTPUT_TOKENS
from milp_lab.bridge import make_server, upstream_model_options

LOCAL_KEY = "sk-local-diagnostics-test-credential"
UPSTREAM_KEY = "private-upstream-diagnostics-key"
PROMPT = "private-prompt-must-not-enter-metadata"
RESULT = {"summary": "fixture", "files": [], "assumptions": [], "risks": [], "approve": True}


@contextmanager
def running(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def upstream(status, records):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            records.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            raw = ("Private upstream error containing " + UPSTREAM_KEY + PROMPT).encode()
            self.send_response(status)
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def env_for(remote, log):
    return {"UPSTREAM_BASE_URL": f"http://127.0.0.1:{remote.server_port}/v1", "UPSTREAM_MODEL": "fixture-model",
            "UPSTREAM_API_KEY": UPSTREAM_KEY, "MILP_GATEWAY_KEY": LOCAL_KEY, "MILP_BRIDGE_LOG": str(log)}


class BackendDiagnosticsTests(unittest.TestCase):
    def test_role_budgets_retry_limit_and_safe_status(self):
        for role, tokens in ROLE_OUTPUT_TOKENS.items():
            process = MagicMock(returncode=0)
            process.communicate.return_value = (json.dumps({"structured_output": RESULT}), "")
            with tempfile.TemporaryDirectory() as tmp, patch("milp_lab.agents.find_claude", return_value="claude"), \
                    patch("milp_lab.agents.subprocess.Popen", return_value=process) as popen:
                ClaudeBackend().call(role, {"private": PROMPT}, Path(tmp))
                env = popen.call_args.kwargs["env"]
                self.assertEqual(env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], str(tokens))
                self.assertEqual(env["CLAUDE_CODE_MAX_RETRIES"], "0")
                self.assertLess(int(env["API_TIMEOUT_MS"]), 180000)
                raw = Path(tmp, "call_status.json").read_text()
                self.assertNotIn(PROMPT, raw)
                status = json.loads(raw)
                self.assertEqual(status["state"], "succeeded")
                self.assertEqual(status["max_output_tokens"], tokens)
                self.assertIn(status["invocation_id"], env["ANTHROPIC_CUSTOM_HEADERS"])

    def test_timeout_persists_machine_readable_failure(self):
        process = MagicMock(returncode=None)
        process.communicate.side_effect = [subprocess.TimeoutExpired("claude", 2), (PROMPT, UPSTREAM_KEY)]
        with tempfile.TemporaryDirectory() as tmp, patch("milp_lab.agents.find_claude", return_value="claude"), \
                patch("milp_lab.agents.subprocess.Popen", return_value=process), patch("milp_lab.agents._kill_process_tree"):
            with self.assertRaises(AgentTimeoutError):
                ClaudeBackend({"timeout_seconds": 2}).call("diagnostic", {}, Path(tmp))
            raw = Path(tmp, "call_status.json").read_text()
            self.assertNotIn(PROMPT, raw)
            self.assertNotIn(UPSTREAM_KEY, raw)
            status = json.loads(raw)
            self.assertTrue(status["timed_out"])
            self.assertEqual(status["error_type"], "AgentTimeoutError")
            self.assertEqual(status["state"], "failed")

    def test_budget_override_validation(self):
        custom = ClaudeBackend({"max_output_tokens": 10000, "max_retries": 1})
        self.assertEqual(custom.max_output_tokens, 10000)
        self.assertEqual(custom.max_retries, 1)
        for config in ({"max_output_tokens": 0}, {"max_output_tokens": True}, {"max_output_tokens": 128001},
                       {"max_retries": -1}, {"max_retries": 0.5}, {"max_retries": True}, {"access_token": "secret"}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                ClaudeBackend(config)

    def test_upstream_4xx_preserved_and_metadata_contains_no_bodies(self):
        for status in (400, 401, 403, 404, 413, 422, 429):
            records = []
            with tempfile.TemporaryDirectory() as tmp, running(upstream(status, records)) as remote:
                log = Path(tmp, "events.jsonl")
                with running(make_server(env_for(remote, log), port=0)) as bridge:
                    request = Request(f"http://127.0.0.1:{bridge.server_port}/v1/messages",
                        data=json.dumps({"model": "milp-agent", "max_tokens": 4096,
                            "messages": [{"role": "user", "content": PROMPT}]}).encode(),
                        headers={"x-api-key": LOCAL_KEY, "x-milp-invocation-id": "a" * 32})
                    with self.assertRaises(HTTPError) as caught:
                        urlopen(request, timeout=5)
                    self.assertEqual(caught.exception.code, status)
                    self.assertEqual(caught.exception.headers["x-should-retry"], "true" if status == 429 else "false")
                    error_body = caught.exception.read().decode()
                raw = log.read_text()
                for secret in (LOCAL_KEY, UPSTREAM_KEY, PROMPT):
                    self.assertNotIn(secret, raw + error_body)
                events = [json.loads(line) for line in raw.splitlines()]
                self.assertEqual(events[0]["event"], "request_started")
                self.assertEqual(events[-1]["upstream_status"], status)
                self.assertEqual(events[-1]["invocation_id"], "a" * 32)
                self.assertEqual(events[-1]["status"], status)
                self.assertEqual(len(records), 2 if status == 429 else 1)

    def test_error_write_after_disconnect_is_suppressed(self):
        # Exercise the actual HTTP handler method without a socket race.
        remote = upstream(400, [])
        with tempfile.TemporaryDirectory() as tmp:
            server = make_server(env_for(remote, Path(tmp, "events.jsonl")), port=0)
            handler = object.__new__(server.RequestHandlerClass)
            handler.send_response = MagicMock(side_effect=BrokenPipeError)
            handler.error("safe error", 400)
            self.assertTrue(handler._disconnected)
            server.server_close()
        remote.server_close()

    def test_thinking_override_is_explicit_per_model_and_narrow(self):
        options = {"fixture-model": {"thinking": {"type": "disabled"}}}
        self.assertEqual(upstream_model_options({"UPSTREAM_MODEL": "fixture-model"}, ()), {})
        for invalid in ({"other-model": options["fixture-model"]}, {"fixture-model": {"api_key": "private"}},
                        {"fixture-model": {"thinking": {"type": "enabled"}}}, {"fixture-model": {"model": "other-model"}}):
            with self.assertRaises(ValueError):
                upstream_model_options({"UPSTREAM_MODEL": "fixture-model", "UPSTREAM_MODEL_OPTIONS": json.dumps(invalid)}, ())
        records = []
        with tempfile.TemporaryDirectory() as tmp, running(upstream(400, records)) as remote:
            env = env_for(remote, Path(tmp, "events.jsonl"))
            env.update(UPSTREAM_MODELS='["fixture-model","another-model"]', UPSTREAM_MODEL_OPTIONS=json.dumps(options))
            with running(make_server(env, port=0)) as bridge:
                for model in ("milp-agent", "another-model"):
                    request = Request(f"http://127.0.0.1:{bridge.server_port}/v1/messages",
                        data=json.dumps({"model": model, "messages": [{"role": "user", "content": "fixture"}]}).encode(),
                        headers={"x-api-key": LOCAL_KEY})
                    with self.assertRaises(HTTPError):
                        urlopen(request, timeout=5)
            self.assertEqual(records[0]["thinking"], {"type": "disabled"})
            self.assertNotIn("thinking", records[1])

    @unittest.skipUnless(os.environ.get("MILP_TEST_CLAUDE"), "Set MILP_TEST_CLAUDE for actual CLI")
    def test_native_cli_fails_fast_on_permanent_rejection(self):
        records = []
        with tempfile.TemporaryDirectory() as tmp, running(upstream(400, records)) as remote:
            log = Path(tmp, "events.jsonl")
            with running(make_server(env_for(remote, log), port=0)) as bridge:
                env = {key: value for key, value in os.environ.items()
                       if not key.startswith(("ANTHROPIC_", "CLAUDE_", "AWS_", "GOOGLE_", "AZURE_"))}
                env.update({"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{bridge.server_port}", "ANTHROPIC_API_KEY": LOCAL_KEY,
                    "MAX_THINKING_TOKENS": "0", "CLAUDE_CONFIG_DIR": str(Path(tmp, "config")),
                    "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
                with patch.dict(os.environ, env, clear=True), self.assertRaises(AgentError):
                    ClaudeBackend({"executable": env["MILP_TEST_CLAUDE"], "model": "milp-agent", "timeout_seconds": 30}).call(
                        "diagnostic", {"private": PROMPT}, Path(tmp))
            # This CLI may perform one immediate compatibility recovery even
            # with API retries disabled; it must not enter a long retry loop.
            self.assertGreaterEqual(len(records), 1)
            self.assertLessEqual(len(records), 2, log.read_text())
            self.assertEqual(records[0]["max_tokens"], 4096)
            status = json.loads(Path(tmp, "call_status.json").read_text())
            self.assertFalse(status["timed_out"])
            self.assertLess(status["elapsed_seconds"], 10)
            events = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(events[0]["invocation_id"], status["invocation_id"])


if __name__ == "__main__":
    unittest.main()
