"""Supervise a local bridge and Studio using a private stdin bootstrap.

Only run-gateway.ps1 supplies the bootstrap. No credential is accepted on argv.
The upstream credential is retained by the bridge, never exported to children.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading

from .agents import AgentError, ClaudeBackend, find_claude, redact, _kill_process_tree
from .bridge import allowed_models, make_server as make_bridge
from .gateway import MODEL_ALIAS, gateway_config


PROFILE_FIELDS = {"base_url", "model", "models", "model_options", "distribution", "bridge_port", "studio_port", "reasoning_effort",
                  "request_timeout_seconds", "header_timeout_fallback_model", "header_timeout_secondary_model"}


def parse_bootstrap(stream) -> tuple[dict, str]:
    """Read exactly one bounded JSON line; errors never echo its contents."""
    line = stream.readline(65537)
    if not line or len(line) > 65536:
        raise ValueError("Missing or oversized private stdin bootstrap")
    try:
        value = json.loads(line)
    except (ValueError, UnicodeError):
        raise ValueError("Invalid private stdin bootstrap") from None
    if not isinstance(value, dict) or set(value) != {"profile", "api_key"}:
        raise ValueError("Bootstrap requires profile and api_key fields")
    profile, key = value["profile"], value["api_key"]
    if not isinstance(profile, dict) or set(profile) - PROFILE_FIELDS:
        raise ValueError("Gateway profile has unsupported fields")
    if any(not isinstance(profile.get(name), str) or not profile[name].strip() for name in ("base_url", "model")):
        raise ValueError("Gateway profile requires base_url and model")
    if not isinstance(key, str) or not key.strip() or any(ord(char) < 32 for char in key):
        raise ValueError("Upstream credential is empty or malformed")
    for name in ("bridge_port", "studio_port"):
        port = profile.get(name, {"bridge_port": 4000, "studio_port": 8765}[name])
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Gateway profile ports must be integers from 0 to 65535")
    effort = profile.get("reasoning_effort")
    if effort is not None and effort not in {"none", "minimal", "low", "medium", "high", "xhigh"}:
        raise ValueError("Invalid optional reasoning_effort")
    request_timeout = profile.get("request_timeout_seconds", 120)
    if (type(request_timeout) not in (int, float) or not math.isfinite(request_timeout)
            or not 0 < request_timeout <= 600):
        raise ValueError("request_timeout_seconds must be a finite number within (0, 600]")
    return profile, key.strip()


def bridge_environment(profile: dict, api_key: str) -> dict[str, str]:
    env = {"UPSTREAM_BASE_URL": profile["base_url"].strip(),
           "UPSTREAM_MODEL": profile["model"].strip(), "UPSTREAM_API_KEY": api_key,
           "MILP_GATEWAY_KEY": "sk-" + secrets.token_urlsafe(32)}
    if profile.get("reasoning_effort") is not None:
        env["UPSTREAM_REASONING_EFFORT"] = profile["reasoning_effort"]
    env["UPSTREAM_MODELS"] = json.dumps(profile.get("models", []))
    env["UPSTREAM_MODEL_OPTIONS"] = json.dumps(profile.get("model_options", {}))
    if "header_timeout_fallback_model" in profile:
        env["MILP_HEADER_TIMEOUT_FALLBACK_MODEL"] = profile["header_timeout_fallback_model"]
    if "header_timeout_secondary_model" in profile:
        env["MILP_HEADER_TIMEOUT_SECONDARY_MODEL"] = profile["header_timeout_secondary_model"]
    allowed_models(env)
    gateway_config(env)
    return env


def client_environment(bridge_env: dict, port: int, inherited: dict | None = None) -> dict:
    env = dict(os.environ if inherited is None else inherited)
    for key in ("UPSTREAM_API_KEY", "MILP_GATEWAY_KEY", "OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(key, None)
    env.update({"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{port}",
                "ANTHROPIC_API_KEY": bridge_env["MILP_GATEWAY_KEY"],
                "ANTHROPIC_MODEL": MODEL_ALIAS, "MAX_THINKING_TOKENS": "0",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "UPSTREAM_MODEL": bridge_env["UPSTREAM_MODEL"],
                "UPSTREAM_MODELS": bridge_env["UPSTREAM_MODELS"]})
    for family in ("HAIKU", "SONNET", "OPUS"):
        env[f"ANTHROPIC_DEFAULT_{family}_MODEL"] = MODEL_ALIAS
    for selector in ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"):
        env.pop(selector, None)
    return env


@contextmanager
def installed_environment(env: dict):
    previous = os.environ.copy()
    os.environ.clear()
    os.environ.update(env)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(previous)


@contextmanager
def running_server(server):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    thread.start()
    try:
        yield thread
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def smoke(timeout: float = 60, context_kib: int = 0) -> dict:
    """Exercise actual Claude Code + StructuredOutput; do not print model text."""
    with tempfile.TemporaryDirectory(prefix="milp-gateway-smoke-") as directory:
        context = {"objective": "Verify the gateway connection and structured proposal schema."}
        if context_kib:
            if not 1 <= context_kib <= 256:
                raise ValueError("Synthetic context must be at most 256 KiB")
            context["synthetic_fixture"] = "".join(
                f"Fixture row {i:06}: synthetic values {i%137:03} {i%313:03}.\n"
                for i in range(context_kib * 32))[:context_kib * 1024]
        result = ClaudeBackend({"model": MODEL_ALIAS, "timeout_seconds": timeout, "max_turns": 3,
            "prompt_override": "This is a connectivity test only. Return summary='Gateway smoke passed', "
            "files=[], assumptions=[], risks=[], approve=true. Do not invent model or solver results."}).call(
                "diagnostic", context, Path(directory))
        if result["files"]:
            raise AgentError("Connectivity test unexpectedly proposed files")
        report = {"smoke_ok": True, "backend": "Claude Code", "structured_output": True,
                  "model_alias": MODEL_ALIAS, "approve": result["approve"]}
        usage = Path(directory, "usage.json")
        if usage.is_file():
            report["usage"] = json.loads(usage.read_text(encoding="utf-8"))
        return report


def run_claude(arguments: list[str], root: Path, env: dict) -> int:
    """Bounded headless CLI passthrough; stdin is reserved for the bootstrap."""
    if arguments[:1] == ["--"]:
        arguments = arguments[1:]
    if not any(item in {"-p", "--print"} for item in arguments):
        raise ValueError("claude mode requires -p or --print; use Studio for interactive work")
    executable = find_claude()
    if not executable:
        raise AgentError("Claude Code executable was not found")
    args = [executable, "--bare", "--no-session-persistence", *arguments]
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                            cwd=root, env=env, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=180)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        _kill_process_tree(proc)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise AgentError("Headless Claude command interrupted or exceeded 180 seconds") from None
    for text, stream in ((out, sys.stdout), (err, sys.stderr)):
        safe = redact(text, env)
        if safe:
            print(safe[:50000], file=stream, end="" if safe.endswith("\n") else "\n")
            if len(safe) > 50000:
                print("[Output truncated at 50,000 characters]", file=stream)
    return proc.returncode


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--smoke-timeout", type=float, default=60)
    parser.add_argument("--smoke-context-kib", type=int, default=0)
    parser.add_argument("mode", choices=("studio", "smoke", "claude", "optimize"), nargs="?", default="studio")
    parser.add_argument("claude_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if not 1 <= args.smoke_timeout <= 120:
        parser.error("--smoke-timeout must be between 1 and 120 seconds")
    if args.mode not in {"claude", "optimize"} and args.claude_args:
        parser.error("Additional CLI arguments require claude or optimize mode")
    if not 0 <= args.smoke_context_kib <= 256 or (args.smoke_context_kib and args.mode != "smoke"):
        parser.error("--smoke-context-kib requires smoke mode and 0 to 256 KiB")
    bridge_env = {}
    try:
        profile, api_key = parse_bootstrap(sys.stdin.buffer)
        bridge_env = bridge_environment(profile, api_key)
        del api_key
        log_dir = args.root.resolve() / ".local"
        log_dir.mkdir(parents=True, exist_ok=True)
        bridge_env["MILP_BRIDGE_LOG"] = str(log_dir / "bridge-requests.jsonl")
        server = make_bridge(bridge_env, port=profile.get("bridge_port", 4000),
                             timeout=profile.get("request_timeout_seconds", 120))
        env = client_environment(bridge_env, server.server_port)
        with running_server(server) as bridge_thread, installed_environment(env):
            if args.mode == "smoke":
                print(json.dumps(smoke(args.smoke_timeout, args.smoke_context_kib), ensure_ascii=False), flush=True)
                return 0
            if args.mode == "claude":
                return run_claude(args.claude_args, args.root.resolve(), env)
            if args.mode == "optimize":
                from .cli import main as run_cli
                arguments = args.claude_args
                if arguments[:1] == ["--"]:
                    arguments = arguments[1:]
                return run_cli(["optimize", *arguments])
            from .studio import make_server as make_studio
            studio = make_studio(args.root.resolve(), profile.get("studio_port", 8765))
            with running_server(studio) as studio_thread:
                print(f"Agent Team Studio: http://127.0.0.1:{studio.server_port}", flush=True)
                print(f"Local gateway ready on 127.0.0.1:{server.server_port}; Ctrl+C stops both services.", flush=True)
                while studio_thread.is_alive() and bridge_thread.is_alive():
                    studio_thread.join(timeout=0.5)
                raise RuntimeError("A local server stopped unexpectedly")
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        detail = redact(str(exc), {**os.environ, **bridge_env})[:600]
        print(f"Gateway launcher failed ({type(exc).__name__}): {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    raise SystemExit(main())
