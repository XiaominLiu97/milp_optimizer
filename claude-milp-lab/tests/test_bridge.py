from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from milp_lab.agents import ClaudeBackend
from milp_lab.bridge import ProtocolError, make_server, to_anthropic, to_openai

PROPOSAL = {"summary": "CLI bridge fixture; no real LLM.", "files": [],
            "assumptions": [], "risks": [], "approve": True}
LOCAL_KEY = "sk-local-bridge-protocol-test-key"
UPSTREAM_KEY = "upstream-key-must-not-leak"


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


def body(**updates):
    return {"model": "milp-agent", "max_tokens": 200, "messages": [{"role": "user", "content": "hello"}], **updates}


def post(url, payload, key=LOCAL_KEY, bearer=False):
    headers = {"content-type": "application/json"}
    headers["authorization" if bearer else "x-api-key"] = "Bearer " + key if bearer else key
    return urlopen(Request(url, data=json.dumps(payload).encode(), headers=headers), timeout=15)


def upstream_server(records):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["content-length"])))
            records.append({"path": self.path, "body": request, "auth": self.headers.get("authorization")})
            if request["messages"][-1].get("content") == "force-upstream-error":
                data = ("Private upstream error: " + UPSTREAM_KEY).encode()
                self.send_response(500)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            tool = next((item["function"] for item in request.get("tools", [])
                         if item["function"]["name"] == "StructuredOutput"), None)
            if tool and not any(message["role"] == "tool" for message in request["messages"]):
                message = {"role": "assistant", "content": None, "tool_calls": [{
                    "id": "call_fixture", "type": "function", "function": {
                        "name": "StructuredOutput", "arguments": json.dumps(PROPOSAL)}}]}
                finish = "tool_calls"
            else:
                message = {"role": "assistant", "content": "done"}
                finish = "stop"
            result = {"id": "chatcmpl-local-fixture", "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                      "usage": {"prompt_tokens": 100, "completion_tokens": 30}}
            data = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def env_for(upstream):
    return {"UPSTREAM_BASE_URL": f"http://127.0.0.1:{upstream.server_port}/v1",
            "UPSTREAM_MODEL": "private-upstream-model", "UPSTREAM_API_KEY": UPSTREAM_KEY,
            "MILP_GATEWAY_KEY": LOCAL_KEY}


class BridgeTests(unittest.TestCase):
    def test_text_tools_and_results_translation(self):
        request = body(system=[{"type": "text", "text": "rules"}], messages=[
            {"role": "user", "content": "compute"},
            {"role": "assistant", "content": [{"type": "text", "text": "working"},
                {"type": "tool_use", "id": "call1", "name": "f", "input": {"x": 1}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call1", "content": "2"}]},
        ], tools=[{"name": "f", "input_schema": {"type": "object"}}],
            tool_choice={"type": "tool", "name": "f", "disable_parallel_tool_use": True})
        translated = to_openai(request, "actual-model")
        self.assertEqual(translated["model"], "actual-model")
        self.assertFalse(translated["stream"])
        self.assertEqual(translated["messages"][0], {"role": "system", "content": "rules"})
        self.assertEqual(translated["messages"][-1], {"role": "tool", "tool_call_id": "call1", "content": "2"})
        self.assertEqual(translated["tool_choice"]["function"]["name"], "f")
        self.assertFalse(translated["parallel_tool_calls"])

    def test_rejects_unsupported_content_and_thinking(self):
        for kind in ("image", "document", "thinking", "redacted_thinking", "unknown"):
            with self.subTest(kind=kind), self.assertRaises(ProtocolError):
                to_openai(body(messages=[{"role": "user", "content": [{"type": kind}]}]), "model")
        with self.assertRaises(ProtocolError):
            to_openai(body(thinking={"type": "enabled", "budget_tokens": 1024}), "model")
        with self.assertRaises(ProtocolError):
            to_openai(body(output_config={"format": {"type": "json_schema"}}), "model")

    def test_response_stop_reasons_and_invalid_tool_arguments(self):
        for before, after in (("stop", "end_turn"), ("length", "max_tokens"), ("content_filter", "refusal")):
            result = to_anthropic({"choices": [{"message": {"content": "x"}, "finish_reason": before}]})
            self.assertEqual(result["stop_reason"], after)
        with self.assertRaises(ProtocolError):
            to_anthropic({"choices": [{"message": {"tool_calls": [{"type": "function", "id": "x",
                "function": {"name": "f", "arguments": "not-json"}}]}, "finish_reason": "tool_calls"}]})

    def test_effort_ignored_unless_operator_opts_in(self):
        request = body(output_config={"effort": "high"})
        self.assertNotIn("reasoning_effort", to_openai(request, "model"))
        self.assertEqual(to_openai(request, "model", "low")["reasoning_effort"], "low")
        with self.assertRaises(ProtocolError):
            to_openai(request, "model", "invalid-effort")

    def test_http_auth_translation_sse_and_token_estimator(self):
        records = []
        with running(upstream_server(records)) as upstream, running(make_server(env_for(upstream), port=0)) as bridge:
            root = f"http://127.0.0.1:{bridge.server_port}"
            with self.assertRaises(HTTPError) as rejected:
                post(root + "/v1/messages", body(), key="wrong")
            self.assertEqual(rejected.exception.code, 401)
            self.assertEqual(records, [])
            with post(root + "/v1/messages", body(), bearer=True) as response:
                self.assertEqual(json.load(response)["content"], [{"type": "text", "text": "done"}])
            self.assertEqual(records[0]["path"], "/v1/chat/completions")
            self.assertEqual(records[0]["auth"], "Bearer " + UPSTREAM_KEY)
            self.assertEqual(records[0]["body"]["model"], "private-upstream-model")
            with post(root + "/v1/messages", body(stream=True)) as response:
                data = response.read().decode()
            self.assertIn("event: message_start", data)
            self.assertIn("event: message_stop", data)
            with post(root + "/v1/messages/count_tokens", body()) as response:
                self.assertIn("approximate", response.headers["x-milp-token-count"])
                self.assertGreater(json.load(response)["input_tokens"], 0)
            self.assertEqual(len(records), 2)

    def test_upstream_error_body_is_not_exposed(self):
        records = []
        with running(upstream_server(records)) as upstream, running(make_server(env_for(upstream), port=0)) as bridge:
            url = f"http://127.0.0.1:{bridge.server_port}/v1/messages"
            with self.assertRaises(HTTPError) as caught:
                post(url, body(messages=[{"role": "user", "content": "force-upstream-error"}]))
            self.assertEqual(caught.exception.code, 502)
            detail = caught.exception.read().decode()
            self.assertNotIn(UPSTREAM_KEY, detail)
            self.assertNotIn(LOCAL_KEY, detail)
            self.assertIn("Upstream HTTP 500", detail)

    def test_malformed_and_unsupported_http_bodies_are_rejected(self):
        records = []
        with running(upstream_server(records)) as upstream, running(make_server(env_for(upstream), port=0)) as bridge:
            url = f"http://127.0.0.1:{bridge.server_port}/v1/messages"
            for payload in ({"invalid": "payload"}, body(messages=[{"role": "user", "content": [{"type": "image"}]}])):
                with self.assertRaises(HTTPError) as caught:
                    post(url, payload)
                self.assertEqual(caught.exception.code, 400)
            self.assertFalse(records)

    @unittest.skipUnless(os.environ.get("MILP_TEST_CLAUDE"), "Set MILP_TEST_CLAUDE for full native CLI bridge test")
    def test_native_claude_through_bridge_to_openai_stub(self):
        records = []
        with running(upstream_server(records)) as upstream, running(make_server(env_for(upstream), port=0)) as bridge, \
                tempfile.TemporaryDirectory() as tmp:
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith(("ANTHROPIC_", "CLAUDE_", "AWS_", "GOOGLE_", "AZURE_"))}
            env.update({"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{bridge.server_port}",
                        "ANTHROPIC_API_KEY": LOCAL_KEY, "MAX_THINKING_TOKENS": "0",
                        "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "0",
                        "CLAUDE_CONFIG_DIR": str(Path(tmp) / "config"),
                        "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
            bridge_errors = []
            original_error = bridge.RequestHandlerClass.error
            def capture_error(handler, message, status=400):
                bridge_errors.append((message, status))
                return original_error(handler, message, status)
            bridge.RequestHandlerClass.error = capture_error
            with patch.dict(os.environ, env, clear=True):
                try:
                    result = ClaudeBackend({"executable": env["MILP_TEST_CLAUDE"], "model": "milp-agent",
                                            "timeout_seconds": 60, "max_turns": 4}).call("diagnostic", {}, Path(tmp))
                except Exception as exc:
                    self.fail(f"CLI integration failed: {exc}; local bridge errors: {bridge_errors}")
            self.assertEqual(result, PROPOSAL)
            self.assertNotIn(LOCAL_KEY, json.dumps(result))
            self.assertNotIn(UPSTREAM_KEY, json.dumps(result))
        tools = {item["function"]["name"] for record in records for item in record["body"].get("tools", [])}
        self.assertIn("StructuredOutput", tools)
        self.assertFalse(tools.intersection({"Read", "Bash", "Edit", "Write"}))
        self.assertTrue(all(record["path"] == "/v1/chat/completions" for record in records))


if __name__ == "__main__":
    unittest.main()
