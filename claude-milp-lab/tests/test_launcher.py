import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from milp_lab.bridge import allowed_models, make_server, to_openai, ProtocolError
from milp_lab.launcher import (bridge_environment, client_environment, installed_environment,
                               main, parse_bootstrap, running_server, smoke)


SECRET = "unit-test-upstream-credential"
PROFILE = {"base_url": "https://example.invalid/v1", "model": "first-model",
           "models": ["first-model", "second-model"], "bridge_port": 0, "studio_port": 0}
RESULT = {"summary": "fixture", "files": [], "assumptions": [], "risks": [], "approve": True}


def bootstrap(profile=None):
    return io.BytesIO((json.dumps({"profile": profile or PROFILE, "api_key": SECRET}) + "\n").encode())


def upstream(records):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["content-length"])))
            records.append((self.path, self.headers.get("authorization"), payload))
            tools = [tool["function"]["name"] for tool in payload.get("tools", [])]
            if "StructuredOutput" in tools and not any(item["role"] == "tool" for item in payload["messages"]):
                message = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_ok", "type": "function",
                    "function": {"name": "StructuredOutput", "arguments": json.dumps(RESULT)}}]}
                finish = "tool_calls"
            else:
                message = {"role": "assistant", "content": "done"}
                finish = "stop"
            data = json.dumps({"id": "chatcmpl-test", "choices": [{"message": message, "finish_reason": finish}],
                               "usage": {"prompt_tokens": 10, "completion_tokens": 10}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


class LauncherTests(unittest.TestCase):
    def test_optimize_mode_runs_cli_with_isolated_bridge_credentials(self):
        import tempfile
        seen = {}
        def run_cli(args):
            seen['args'] = args
            seen['env'] = dict(os.environ)
            return 7
        with tempfile.TemporaryDirectory() as temp, \
                patch('sys.stdin', SimpleNamespace(buffer=bootstrap())), \
                patch('milp_lab.cli.main', side_effect=run_cli):
            code = main(['--root', temp, 'optimize', '--project', 'fixture', '--team', 'team.json'])
        self.assertEqual(code, 7)
        self.assertEqual(seen['args'], ['optimize','--project','fixture','--team','team.json'])
        self.assertNotIn(SECRET, seen['env'].values())
        self.assertTrue(seen['env']['ANTHROPIC_BASE_URL'].startswith('http://127.0.0.1:'))

    def test_profile_preserves_only_explicit_per_model_options(self):
        options = {"first-model": {"thinking": {"type": "disabled"}}}
        profile, key = parse_bootstrap(bootstrap({**PROFILE, "model_options": options}))
        env = bridge_environment(profile, key)
        self.assertEqual(json.loads(env["UPSTREAM_MODEL_OPTIONS"]), options)
        self.assertNotIn("UPSTREAM_MODEL_OPTIONS", client_environment(env, 1234, {}))

    def test_bootstrap_validation_does_not_echo_secrets(self):
        profile, key = parse_bootstrap(bootstrap())
        self.assertEqual(profile, PROFILE)
        self.assertEqual(key, SECRET)
        for raw in (b"x" * 65537, b'{"api_key":"private-value"}', b"bad-json"):
            with self.assertRaises(ValueError) as error:
                parse_bootstrap(io.BytesIO(raw))
            self.assertNotIn("private-value", str(error.exception))
        with self.assertRaises(ValueError):
            parse_bootstrap(bootstrap({**PROFILE, "api_key": SECRET}))

    def test_secret_is_never_exported_to_clients(self):
        env = bridge_environment(PROFILE, SECRET)
        other = bridge_environment(PROFILE, SECRET)
        self.assertNotEqual(env["MILP_GATEWAY_KEY"], other["MILP_GATEWAY_KEY"])
        client = client_environment(env, 1234, {"UPSTREAM_API_KEY": SECRET, "OPENAI_API_KEY": SECRET,
            "ANTHROPIC_AUTH_TOKEN": "stale", "CLAUDE_CODE_USE_BEDROCK": "1", "PATH": "example"})
        self.assertNotIn(SECRET, client.values())
        self.assertEqual(client["ANTHROPIC_BASE_URL"], "http://127.0.0.1:1234")
        self.assertEqual(client["ANTHROPIC_API_KEY"], env["MILP_GATEWAY_KEY"])
        self.assertEqual(client["ANTHROPIC_DEFAULT_HAIKU_MODEL"], "milp-agent")
        self.assertEqual(client["MAX_THINKING_TOKENS"], "0")
        self.assertNotIn("CLAUDE_CODE_USE_BEDROCK", client)
        self.assertEqual(json.loads(client["UPSTREAM_MODELS"]), PROFILE["models"])

    def test_environment_restored_even_on_error(self):
        before = os.environ.copy()
        with self.assertRaises(RuntimeError):
            with installed_environment({"temporary": "value"}):
                self.assertEqual(dict(os.environ), {"temporary": "value"})
                raise RuntimeError("fixture")
        self.assertEqual(dict(os.environ), before)

    def test_smoke_uses_real_backend_interface_but_prints_no_model_text(self):
        with patch("milp_lab.launcher.ClaudeBackend") as backend:
            backend.return_value.call.return_value = {**RESULT, "summary": SECRET}
            report = smoke(20)
            self.assertEqual(backend.call_args.args[0]["timeout_seconds"], 20)
            role, context, workdir = backend.return_value.call.call_args.args
            self.assertEqual(role, "diagnostic")
            self.assertNotIn(SECRET, json.dumps(context))
            self.assertNotIn(SECRET, json.dumps(report))
            self.assertFalse(workdir.exists())

    def test_allowed_model_routes_and_rejects_unknown(self):
        body = {"model": "milp-agent", "max_tokens": 20, "messages": [{"role": "user", "content": "ping"}]}
        self.assertEqual(to_openai(body, "first-model")["model"], "first-model")
        for model in PROFILE["models"]:
            self.assertEqual(to_openai({**body, "model": model}, "first-model", models=tuple(PROFILE["models"]))["model"], model)
        with self.assertRaises(ProtocolError):
            to_openai({**body, "model": "unknown"}, "first-model", models=tuple(PROFILE["models"]))
        with self.assertRaises(ProtocolError):
            to_openai({**body, "model": "first-model"}, "first-model")
        with self.assertRaises(ValueError):
            allowed_models({"UPSTREAM_MODELS": '["bad\\nmodel"]'})

    def test_http_routes_two_models_without_changing_endpoint(self):
        records = []
        remote = upstream(records)
        profile = {**PROFILE, "base_url": f"http://127.0.0.1:{remote.server_port}/v1"}
        env = bridge_environment(profile, SECRET)
        bridge = make_server(env, port=0)
        headers = {"x-api-key": env["MILP_GATEWAY_KEY"], "content-type": "application/json"}
        base = f"http://127.0.0.1:{bridge.server_port}"
        with running_server(remote), running_server(bridge):
            with urlopen(Request(base + "/v1/models", headers=headers), timeout=5) as response:
                listed = json.load(response)
            self.assertEqual([item["id"] for item in listed["data"]], ["milp-agent", *PROFILE["models"]])
            for model in PROFILE["models"]:
                body = {"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 20}
                with urlopen(Request(base + "/v1/messages", data=json.dumps(body).encode(), headers=headers), timeout=5) as response:
                    self.assertEqual(json.load(response)["model"], model)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(base + "/v1/messages", data=json.dumps({**body, "model": "unknown"}).encode(), headers=headers), timeout=5)
            self.assertEqual(error.exception.code, 400)
        self.assertEqual([record[2]["model"] for record in records], PROFILE["models"])
        self.assertTrue(all(record[0] == "/v1/chat/completions" and record[1] == "Bearer " + SECRET for record in records))

    @unittest.skipUnless(os.environ.get("MILP_TEST_CLAUDE"), "Set MILP_TEST_CLAUDE for the native CLI integration")
    def test_native_cli_smoke_through_launcher(self):
        records = []
        remote = upstream(records)
        profile = {**PROFILE, "base_url": f"http://127.0.0.1:{remote.server_port}/v1"}
        output, errors = io.StringIO(), io.StringIO()
        with running_server(remote), patch.dict(os.environ, {"CLAUDE_EXECUTABLE": os.environ["MILP_TEST_CLAUDE"]}), \
                patch("sys.stdin", SimpleNamespace(buffer=bootstrap(profile))), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = main(["--smoke-timeout", "60", "smoke"])
        self.assertEqual(code, 0, errors.getvalue())
        self.assertTrue(json.loads(output.getvalue())["smoke_ok"])
        self.assertNotIn(SECRET, output.getvalue() + errors.getvalue())
        self.assertTrue(records)
        self.assertTrue(all(record[2]["model"] == "first-model" for record in records))
        for _, _, payload in records:
            self.assertNotIn(SECRET, json.dumps(payload))
            names = [tool["function"]["name"] for tool in payload.get("tools", [])]
            self.assertFalse(set(names) & {"Read", "Bash", "Glob", "Grep", "Write", "Edit"})


if __name__ == "__main__":
    unittest.main()
