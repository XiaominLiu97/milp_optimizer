"""Opt-in native Claude CLI test against a local deterministic API stub.

No real LLM or gateway credential is used. Run with MILP_TEST_CLAUDE pointing
at the native binary. This verifies CLI flags/protocol, not model capability.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from milp_lab.agents import ClaudeBackend


PROPOSAL = {"summary": "Local protocol fixture; no LLM called.", "files": [],
            "assumptions": [], "risks": [], "approve": True}


@unittest.skipUnless(os.environ.get("MILP_TEST_CLAUDE"), "Set MILP_TEST_CLAUDE for native CLI protocol test")
class NativeClaudeProtocolTests(unittest.TestCase):
    def test_native_cli_structured_output_with_no_filesystem_tools(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def json_response(self, value, status=200):
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.json_response({"data": [], "has_more": False, "first_id": None, "last_id": None})

            def do_POST(self):
                size = int(self.headers.get("content-length", "0"))
                if size > 2_000_000:
                    self.json_response({"error": "too large"}, 413)
                    return
                body = json.loads(self.rfile.read(size))
                if self.path.split("?")[0].endswith("/count_tokens"):
                    self.json_response({"input_tokens": 100})
                    return
                if not self.path.split("?")[0].endswith("/messages"):
                    self.json_response({"error": "unknown local route"}, 404)
                    return
                requests.append(body)
                tools = {t.get("name") for t in body.get("tools", [])}
                already_called = any(
                    block.get("type") == "tool_use" and block.get("name") == "StructuredOutput"
                    for message in body.get("messages", [])
                    if isinstance(message.get("content"), list)
                    for block in message["content"] if isinstance(block, dict)
                )
                if "StructuredOutput" in tools and not already_called:
                    content = [{"type": "tool_use", "id": "toolu_protocol_fixture",
                                "name": "StructuredOutput", "input": PROPOSAL}]
                    stop = "tool_use"
                else:
                    content = [{"type": "text", "text": json.dumps(PROPOSAL)}]
                    stop = "end_turn"
                message = {"id": "msg_protocol_fixture", "type": "message", "role": "assistant",
                           "content": content, "model": body.get("model", "local-fixture"),
                           "stop_reason": stop, "stop_sequence": None,
                           "usage": {"input_tokens": 100, "output_tokens": 50}}
                if not body.get("stream"):
                    self.json_response(message)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.send_header("connection", "close")
                self.end_headers()
                self.close_connection = True

                def event(kind, value):
                    self.wfile.write(("event: " + kind + "\ndata: " + json.dumps(value) + "\n\n").encode())
                    self.wfile.flush()

                initial = {**message, "content": [], "stop_reason": None,
                           "usage": {"input_tokens": 100, "output_tokens": 0}}
                event("message_start", {"type": "message_start", "message": initial})
                for index, block in enumerate(content):
                    if block["type"] == "tool_use":
                        start = {**block, "input": {}}
                        delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                    else:
                        start = {"type": "text", "text": ""}
                        delta = {"type": "text_delta", "text": block["text"]}
                    event("content_block_start", {"type": "content_block_start", "index": index, "content_block": start})
                    event("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta})
                    event("content_block_stop", {"type": "content_block_stop", "index": index})
                event("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                        "usage": {"output_tokens": 50}})
                event("message_stop", {"type": "message_stop"})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                env = {key: value for key, value in os.environ.items()
                       if not key.startswith(("ANTHROPIC_", "CLAUDE_", "AWS_", "GOOGLE_", "AZURE_"))}
                env.update({
                    "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                    "ANTHROPIC_API_KEY": "sk-local-protocol-fixture-not-a-real-key",
                    "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "0",
                    "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost",
                    "CLAUDE_CONFIG_DIR": str(Path(tmp) / "claude-config"),
                })
                with patch.dict(os.environ, env, clear=True):
                    result = ClaudeBackend({"executable": env["MILP_TEST_CLAUDE"],
                                            "model": "local-fixture", "timeout_seconds": 60,
                                            "max_turns": 4}).call("diagnostic", {"fixture": True}, Path(tmp))
                self.assertEqual(result, PROPOSAL)
            self.assertTrue(requests, "Claude CLI must call the local endpoint")
            advertised = {t.get("name") for r in requests for t in r.get("tools", [])}
            self.assertFalse(advertised.intersection({"Read", "Write", "Edit", "Bash", "Glob", "Grep"}))
            self.assertIn("StructuredOutput", advertised, "CLI should inject its structured result tool")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
