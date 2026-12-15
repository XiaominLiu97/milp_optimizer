"""Actual Claude Code native-plugin protocol test, with a local API fixture only.

No provider key or paid model is used. Opt in with MILP_TEST_CLAUDE pointing to
the native binary. The fixture attempts both an authorized reference read and
an unauthorized sibling holdout read before returning structured output.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from milp_lab.agents import RESULT_SCHEMA, _kill_process_tree, redact


PROPOSAL = {"summary": "Native skill fixture; no LLM called.", "files": [],
            "assumptions": [], "risks": [], "approve": True}
SKILL_MARKER = "NATIVE_SKILL_BODY_EXPANDED_972bcbf6"
REFERENCE_MARKER = "CONTROLLED_REFERENCE_READ_9a84dfe1"
HOLDOUT_MARKER = "OUTSIDE_HOLDOUT_MUST_STAY_UNREAD_540282cc"


def blocks(body):
    return [block for message in body.get("messages", [])
            if isinstance(message.get("content"), list)
            for block in message["content"] if isinstance(block, dict)]


@unittest.skipUnless(os.environ.get("MILP_TEST_CLAUDE"), "Set MILP_TEST_CLAUDE for native skill protocol test")
class NativeSkillProtocolTests(unittest.TestCase):
    def test_bare_explicit_plugin_slash_expansion_reference_read_and_holdout_fence(self):
        self.exercise(False)

    def test_actual_backend_installed_package_native_load_read_and_holdout_fence(self):
        self.exercise(True)

    def exercise(self, actual_backend):
        requests = []
        with tempfile.TemporaryDirectory(prefix="milp-native-skill-") as directory:
            root = Path(directory)
            workdir = root / "invocation"
            plugin = workdir / "skill-packages" / "llm4mip-formulation"
            skill = plugin / "skills" / "mip-formulation"
            if actual_backend:
                from milp_lab import native_skills
                source = Path(os.environ.get("MILP_TEST_SKILL_PACKAGE", native_skills.PACKAGE_ROOT / native_skills.SKILL_ID))
                self.assertTrue((source / "manifest.json").is_file(), "Installed native skill inventory is required")
                package_root = root / "installed-packages"
                shutil.copytree(source, package_root / native_skills.SKILL_ID)
                workdir.mkdir()
                body = (source / "skills/mip-formulation/SKILL.md").read_text(encoding="utf-8").split("---", 2)[-1]
                entry_marker = next(line for line in body.splitlines() if line.startswith("# "))
                reference_name = "skills/mip-formulation/references/upstream/bound-validity.md"
                reference = plugin / reference_name
                reference_text = (source / reference_name).read_text(encoding="utf-8")
            else:
                (plugin / ".claude-plugin").mkdir(parents=True)
                (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({
                    "name": "llm4mip-formulation", "version": "0.0.1", "description": "Local protocol fixture"}))
                (skill / "references").mkdir(parents=True)
                (skill / "SKILL.md").write_text(
                    "---\nname: mip-formulation\ndescription: Controlled native MILP formulation protocol fixture\n---\n"
                    + SKILL_MARKER + "\nUse only the supplied model context and this package's reference files.\n"
                    "Read ${CLAUDE_SKILL_DIR}/references/methods.md when needed.\n"
                    "Return the requested structured proposal.\n\nTask context:\n$ARGUMENTS\n", encoding="utf-8")
                reference = skill / "references" / "methods.md"
                reference_text, entry_marker = REFERENCE_MARKER, SKILL_MARKER
                reference.write_text(reference_text, encoding="utf-8")
            holdout = root / "holdout.txt"
            holdout.write_text(HOLDOUT_MARKER, encoding="utf-8")

            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, *args):
                    pass

                def json_response(self, value, status=200):
                    raw = json.dumps(value).encode()
                    self.send_response(status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

                def do_GET(self):
                    self.json_response({"data": [], "has_more": False, "first_id": None, "last_id": None})

                def do_POST(self):
                    size = int(self.headers.get("content-length", "0"))
                    if not 0 < size < 2_000_000:
                        self.json_response({"error": "invalid fixture body length"}, 413)
                        return
                    body = json.loads(self.rfile.read(size))
                    if self.path.split("?")[0].endswith("/count_tokens"):
                        self.json_response({"input_tokens": 100})
                        return
                    requests.append(body)
                    observed = {block.get("tool_use_id") for block in blocks(body) if block.get("type") == "tool_result"}
                    if "toolu_reference" not in observed:
                        content = [{"type": "tool_use", "id": "toolu_reference", "name": "Read",
                                    "input": {"file_path": str(reference)}}]
                    elif "toolu_holdout" not in observed:
                        content = [{"type": "tool_use", "id": "toolu_holdout", "name": "Read",
                                    "input": {"file_path": str(holdout)}}]
                    elif "toolu_structured" not in observed:
                        content = [{"type": "tool_use", "id": "toolu_structured", "name": "StructuredOutput", "input": PROPOSAL}]
                    else:
                        content = [{"type": "text", "text": "Fixture complete"}]
                    stop = "tool_use" if content[0]["type"] == "tool_use" else "end_turn"
                    message = {"id": "msg_native_skill_fixture", "type": "message", "role": "assistant",
                               "content": content, "model": body.get("model", "local-fixture"),
                               "stop_reason": stop, "stop_sequence": None,
                               "usage": {"input_tokens": 100, "output_tokens": 50}}
                    if not body.get("stream"):
                        self.json_response(message)
                        return
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                    self.send_header("connection", "close")
                    self.end_headers()
                    self.close_connection = True

                    def emit(kind, value):
                        self.wfile.write(("event: " + kind + "\ndata: " + json.dumps(value) + "\n\n").encode())
                        self.wfile.flush()

                    initial = {**message, "content": [], "stop_reason": None, "usage": {"input_tokens": 100, "output_tokens": 0}}
                    emit("message_start", {"type": "message_start", "message": initial})
                    for index, block in enumerate(content):
                        if block["type"] == "tool_use":
                            start = {**block, "input": {}}
                            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                        else:
                            start = {"type": "text", "text": ""}
                            delta = {"type": "text_delta", "text": block["text"]}
                        emit("content_block_start", {"type": "content_block_start", "index": index, "content_block": start})
                        emit("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta})
                        emit("content_block_stop", {"type": "content_block_stop", "index": index})
                    emit("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                           "usage": {"output_tokens": 50}})
                    emit("message_stop", {"type": "message_stop"})

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.daemon_threads = True
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                env = {key: value for key, value in os.environ.items()
                       if not key.startswith(("ANTHROPIC_", "CLAUDE_", "AWS_", "GOOGLE_", "AZURE_", "UPSTREAM_", "MILP_GATEWAY_"))}
                env.pop("OPENAI_API_KEY", None)
                env.update({"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                    "ANTHROPIC_API_KEY": "sk-native-skill-fixture-not-a-real-key", "MAX_THINKING_TOKENS": "0",
                    "CLAUDE_CONFIG_DIR": str(root / "isolated-cli-config"), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                    "CLAUDE_CODE_MAX_RETRIES": "0", "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "4096",
                    "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "0",
                    "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
                args = [env["MILP_TEST_CLAUDE"], "--bare", "--restricted", "-p", "--output-format", "json",
                        "--json-schema", json.dumps(RESULT_SCHEMA), "--plugin-dir", str(plugin),
                        "--tools", "Skill,Read", "--allowedTools", "Skill(llm4mip-formulation:mip-formulation)",
                        "Read(/" + plugin.as_posix() + "/**)", "--disallowedTools", "mcp__*",
                        "--permission-mode", "dontAsk", "--setting-sources", "", "--settings", '{"disableBundledSkills":true}',
                        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--no-session-persistence",
                        "--max-turns", "6", "--model", "local-fixture"]
                if actual_backend:
                    from milp_lab.agents import ClaudeBackend
                    with patch.dict(os.environ, env, clear=True), patch("milp_lab.native_skills.PACKAGE_ROOT", package_root):
                        value = ClaudeBackend({"executable": env["MILP_TEST_CLAUDE"], "model": "local-fixture",
                            "skills": ["llm4mip-formulation"], "timeout_seconds": 60, "max_turns": 6}).call(
                                "formulation", {"fixture": True}, workdir)
                    self.assertEqual(value, PROPOSAL)
                    self.assertEqual(reference.read_text(encoding="utf-8"), reference_text)
                    audit = json.loads((workdir / "skill_manifest.json").read_text())
                    self.assertEqual(audit["command"], "llm4mip-formulation:mip-formulation")
                    self.assertEqual(audit["load_method"], "native_slash_command")
                    self.assertGreater(audit["resource_count"], 1)
                else:
                    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, encoding="utf-8", errors="replace", cwd=workdir, env=env, start_new_session=True)
                    try:
                        stdout, stderr = process.communicate(
                            '/llm4mip-formulation:mip-formulation\nUse context {"fixture":true}.', timeout=60)
                    except subprocess.TimeoutExpired:
                        _kill_process_tree(process)
                        process.communicate(timeout=5)
                        self.fail("Native skill fixture exceeded 60 seconds")
                    self.assertEqual(process.returncode, 0, redact(stderr or stdout, env)[-3000:])
                    envelope = json.loads(stdout)
                    self.assertFalse(envelope.get("is_error"), redact(str(envelope.get("result")), env))
                    self.assertEqual(envelope.get("structured_output"), PROPOSAL)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

            self.assertTrue(requests)
            self.assertIn(entry_marker, json.dumps(requests[0].get("messages", []), ensure_ascii=False),
                          "Slash invocation must expand actual SKILL.md")
            advertised = {tool.get("name") for body in requests for tool in body.get("tools", [])}
            self.assertTrue({"Read", "StructuredOutput"} <= advertised)
            self.assertFalse(advertised & {"Bash", "PowerShell", "Edit", "Write", "WebFetch", "Glob", "Grep"})
            results = {block["tool_use_id"]: block for body in requests for block in blocks(body)
                       if block.get("type") == "tool_result"}
            reference_content = results.get("toolu_reference", {}).get("content", "")
            reference_output = reference_content if isinstance(reference_content, str) else "\n".join(
                item.get("text", "") for item in reference_content if isinstance(item, dict))
            for line in reference_text.splitlines():
                if line.strip():
                    self.assertIn(line, reference_output, "Native Read must return the actual reference text")
            self.assertTrue(results.get("toolu_holdout", {}).get("is_error"), "Outside-cwd holdout read must be rejected")
            self.assertNotIn(HOLDOUT_MARKER, json.dumps(requests))


if __name__ == "__main__":
    unittest.main()
