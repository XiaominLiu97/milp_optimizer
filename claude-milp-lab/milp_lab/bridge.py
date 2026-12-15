"""Minimal local Anthropic Messages -> OpenAI Chat Completions bridge.

Only text and function tools are supported. Upstream responses are buffered,
then emitted as Anthropic SSE when requested; this is NOT token-by-token upstream
streaming. Token counts are approximate character-based estimates, not billing
or context-window guarantees. Anthropic effort hints are not preserved; explicitly
set UPSTREAM_REASONING_EFFORT for a provider that supports that OpenAI field.
No third-party Python dependency is required.
"""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from email.utils import parsedate_to_datetime
import os
from pathlib import Path
import re
import random
import socket
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid

from .gateway import MODEL_ALIAS, gateway_config

MAX_BODY = 8 * 1024 * 1024


class ProtocolError(ValueError):
    pass


def _text(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        raise ProtocolError("Content must be text or an array of text blocks")
    pieces = []
    for block in value:
        if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
            raise ProtocolError("Only text blocks are supported; images, PDFs and thinking are unsupported")
        pieces.append(block["text"])
    return "\n".join(pieces)


def allowed_models(environ: dict) -> tuple[str, ...]:
    """Validate an optional fixed allowlist; model IDs never select endpoints."""
    try:
        models = json.loads(environ.get("UPSTREAM_MODELS", "[]"))
    except (ValueError, TypeError):
        raise ValueError("UPSTREAM_MODELS must be a JSON array of model IDs") from None
    if (not isinstance(models, list) or len(models) > 1024 or any(
            not isinstance(item, str) or not item or len(item) > 256 or item != item.strip()
            or any(ord(char) < 32 for char in item) for item in models)):
        raise ValueError("UPSTREAM_MODELS must contain nonempty model IDs without control characters")
    return tuple(dict.fromkeys(item for item in models if item != MODEL_ALIAS))


def upstream_model_options(environ: dict, models: tuple[str, ...]) -> dict:
    """An explicit provider thinking switch; never arbitrary body or URL overrides."""
    try:
        options = json.loads(environ.get("UPSTREAM_MODEL_OPTIONS", "{}"))
    except (ValueError, TypeError):
        raise ValueError("UPSTREAM_MODEL_OPTIONS must be a JSON object") from None
    permitted = {environ["UPSTREAM_MODEL"], *models}
    if not isinstance(options, dict) or any(model not in permitted for model in options):
        raise ValueError("Model options must target configured upstream model IDs")
    for value in options.values():
        if value != {"thinking": {"type": "disabled"}}:
            raise ValueError("Only the exact per-model thinking disabled option is supported")
    return options


def to_openai(body: dict, model: str, reasoning_effort: str | None = None,
              models: tuple[str, ...] = ()) -> dict:
    """Translate the supported subset; unsupported content is rejected explicitly."""
    if not isinstance(body, dict) or not isinstance(body.get("model"), str):
        raise ProtocolError("A configured model ID is required")
    requested = body["model"]
    if requested != MODEL_ALIAS and requested not in models:
        raise ProtocolError("Model is not in the configured gateway allowlist")
    model = model if requested == MODEL_ALIAS else requested
    thinking = body.get("thinking")
    if thinking and (not isinstance(thinking, dict) or thinking.get("type") != "disabled"):
        raise ProtocolError("Extended thinking is unsupported; set MAX_THINKING_TOKENS=0 in Claude Code")
    if body.get("context_management") or body.get("output_format"):
        raise ProtocolError("Context management and native structured-output formats are unsupported")
    output_config = body.get("output_config") or {}
    if not isinstance(output_config, dict) or set(output_config) - {"effort"}:
        raise ProtocolError("Only tool-based structured output is supported")
    if body.get("top_k") is not None:
        raise ProtocolError("top_k has no portable OpenAI Chat Completions mapping")
    messages = []
    if body.get("system"):
        messages.append({"role": "system", "content": _text(body["system"])})
    source_messages = body.get("messages")
    if not isinstance(source_messages, list) or not source_messages:
        raise ProtocolError("messages must be a nonempty array")
    for item in source_messages:
        if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
            raise ProtocolError("Only user and assistant message roles are supported")
        role, content = item["role"], item.get("content")
        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue
        if not isinstance(content, list):
            raise ProtocolError("Message content must be a string or block array")
        texts, calls, results = [], [], []
        for block in content:
            if not isinstance(block, dict):
                raise ProtocolError("Invalid content block")
            kind = block.get("type")
            if kind == "text":
                texts.append(_text([block]))
            elif kind == "tool_use" and role == "assistant":
                if not all(isinstance(block.get(k), str) and block[k] for k in ("id", "name")):
                    raise ProtocolError("Tool use requires a name and id")
                if not isinstance(block.get("input"), dict):
                    raise ProtocolError("Tool input must be an object")
                calls.append({"id": block["id"], "type": "function", "function": {
                    "name": block["name"], "arguments": json.dumps(block["input"], allow_nan=False)}})
            elif kind == "tool_result" and role == "user":
                if not isinstance(block.get("tool_use_id"), str):
                    raise ProtocolError("Tool result requires tool_use_id")
                text = _text(block.get("content", ""))
                results.append({"role": "tool", "tool_call_id": block["tool_use_id"],
                                "content": ("[tool error] " if block.get("is_error") else "") + text})
            else:
                raise ProtocolError("Unsupported content block or tool block in the wrong role")
        messages.extend(results)
        if texts or calls:
            message = {"role": role, "content": "\n".join(texts) if texts else None}
            if calls:
                message["tool_calls"] = calls
            messages.append(message)
    output = {"model": model, "messages": messages, "stream": False}
    tokens = body.get("max_tokens", 1024)
    if type(tokens) is not int or tokens <= 0:
        raise ProtocolError("max_tokens must be a positive integer")
    output["max_tokens"] = tokens
    for key in ("temperature", "top_p"):
        if key in body:
            output[key] = body[key]
    if body.get("stop_sequences"):
        output["stop"] = body["stop_sequences"]
    # Effort is a nonportable inference hint; tool/schema semantics are preserved,
    # but its tuning is intentionally omitted unless the operator opts in.
    if reasoning_effort is not None:
        if reasoning_effort not in {"none", "minimal", "low", "medium", "high", "xhigh"}:
            raise ProtocolError("Invalid UPSTREAM_REASONING_EFFORT")
        output["reasoning_effort"] = reasoning_effort
    tools = body.get("tools", [])
    if not isinstance(tools, list):
        raise ProtocolError("tools must be an array")
    if tools:
        converted = []
        for tool in tools:
            if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not isinstance(tool.get("input_schema"), dict):
                raise ProtocolError("Only custom function tools with input_schema are supported")
            function = {"name": tool["name"], "parameters": tool["input_schema"]}
            if tool.get("description"):
                function["description"] = tool["description"]
            converted.append({"type": "function", "function": function})
        output["tools"] = converted
    choice = body.get("tool_choice")
    if choice:
        if not isinstance(choice, dict):
            raise ProtocolError("tool_choice must be an object")
        kind = choice.get("type")
        if kind in {"auto", "any", "none"}:
            output["tool_choice"] = {"auto": "auto", "any": "required", "none": "none"}[kind]
        elif kind == "tool" and isinstance(choice.get("name"), str):
            output["tool_choice"] = {"type": "function", "function": {"name": choice["name"]}}
        else:
            raise ProtocolError("Unsupported tool_choice")
        if "disable_parallel_tool_use" in choice:
            output["parallel_tool_calls"] = not bool(choice["disable_parallel_tool_use"])
    return output


def to_anthropic(response: dict, model: str = MODEL_ALIAS) -> dict:
    try:
        choice = response["choices"][0]
        message, finish = choice["message"], choice["finish_reason"]
        content = []
        if message.get("content"):
            content.append({"type": "text", "text": _text(message["content"])})
        for call in message.get("tool_calls") or []:
            if call.get("type") != "function":
                raise ProtocolError("Unsupported upstream tool call")
            arguments = json.loads(call["function"]["arguments"])
            if not isinstance(arguments, dict):
                raise ProtocolError("Upstream tool arguments must be a JSON object")
            content.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"], "input": arguments})
        reason = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens", "content_filter": "refusal"}[finish]
        usage = response.get("usage") or {}
        return {"id": "msg_" + uuid.uuid4().hex, "type": "message", "role": "assistant",
                "model": model, "content": content, "stop_reason": reason, "stop_sequence": None,
                "usage": {"input_tokens": int(usage.get("prompt_tokens", 0)),
                          "output_tokens": int(usage.get("completion_tokens", 0))}}
    except (KeyError, IndexError, TypeError, ValueError):
        raise ProtocolError("Upstream did not return a supported Chat Completions response") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward an upstream Authorization header to a redirect.


def _retry_after(value):
    """Parse an upstream Retry-After as delay seconds, ignoring malformed values."""
    value = (value or '').strip()
    if not value:
        return None
    if value.isascii() and value.isdecimal():
        # Even a nonsensically large duration must never trigger an early retry.
        return int(value) if len(value) < 12 else 10**12
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is not None:
            return max(0, math.ceil((when - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def make_server(environ: dict[str, str] | None = None, port: int = 4000, timeout: float = 120):
    env = dict(os.environ if environ is None else environ)
    gateway_config(env)  # Shared credential/base-URL validation, no LiteLLM import.
    models = allowed_models(env)
    model_options = upstream_model_options(env, models)
    header_backup = env.get("MILP_HEADER_TIMEOUT_FALLBACK_MODEL")
    secondary = env.get("MILP_HEADER_TIMEOUT_SECONDARY_MODEL")
    if secondary is not None and (not header_backup or not isinstance(secondary, str)
                                  or secondary == header_backup or secondary not in model_options):
        raise ValueError("Secondary timeout model must be a distinct configured thinking-disabled fallback")
    if header_backup is not None and (
            not isinstance(header_backup, str) or header_backup not in model_options):
        raise ValueError("Header timeout fallback must name a configured thinking-disabled model")
    if not math.isfinite(timeout) or not 0 < timeout <= 600:
        raise ValueError("Bridge timeout must be within (0, 600] seconds")
    effort = env.get("UPSTREAM_REASONING_EFFORT") or None
    if effort is not None and effort not in {"none", "minimal", "low", "medium", "high", "xhigh"}:
        raise ValueError("Invalid UPSTREAM_REASONING_EFFORT")
    endpoint = env["UPSTREAM_BASE_URL"].rstrip("/") + "/chat/completions"
    slots = threading.BoundedSemaphore(8)
    # Keys are configured model IDs only. Remember a failed route only after an
    # alternate has delivered usable output; an outage must not poison all routes.
    recent_routes = {}
    route_lock = threading.Lock()
    log_path = Path(env["MILP_BRIDGE_LOG"]) if env.get("MILP_BRIDGE_LOG") else None
    log_lock = threading.Lock()
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)

    def record(event):
        # Only fixed metadata fields assembled below enter this file. Never add
        # arbitrary provider data, errors, prompts, HTTP headers, or endpoint URLs.
        if log_path:
            try:
                with log_lock, log_path.open("a", encoding="utf-8") as output:
                    output.write(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), **event}, allow_nan=False) + "\n")
            except OSError:
                pass  # Diagnostics must not turn a successful model call into a retry.

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            self.connection.settimeout(15)

        def log_message(self, *args):
            pass  # Never log headers, bodies, URLs or secrets.

        def respond(self, data, status=200, extra=None):
            payload = json.dumps(data, allow_nan=False).encode()
            self._status = status
            self.close_connection = True
            try:
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                self.send_header("connection", "close")
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError, TimeoutError, socket.timeout):
                self._disconnected = True

        def error(self, message, status=400):
            kind = {401: "authentication_error", 403: "permission_error", 404: "not_found_error",
                    413: "request_too_large", 429: "rate_limit_error", 504: "timeout_error"}.get(
                        status, "invalid_request_error" if status < 500 else "api_error")
            retryable = getattr(self, "_retryable", status in {408, 409, 429} or status >= 500)
            headers = {"x-should-retry": "true" if retryable else "false"}
            if status == 429 and getattr(self, "_retry_after", None) is not None:
                headers["retry-after"] = str(self._retry_after)
            self.respond({"type": "error", "error": {"type": kind, "message": message}}, status, headers)

        def authorized(self):
            key = self.headers.get("x-api-key", "")
            authorization = self.headers.get("authorization", "")
            if authorization.lower().startswith("bearer "):
                key = authorization[7:]
            if not hmac.compare_digest(key.encode(), env["MILP_GATEWAY_KEY"].encode()):
                self.error("Invalid local bridge credential", 401)
                return False
            return True

        def do_GET(self):
            if not self.authorized():
                return
            if self.path.split("?")[0] != "/v1/models":
                self.error("Unknown endpoint", 404)
                return
            listed = (MODEL_ALIAS, *models)
            self.respond({"data": [{"id": model, "type": "model", "display_name": model,
                                     "created_at": "2026-12-07T00:00:00Z"} for model in listed],
                          "has_more": False, "first_id": listed[0], "last_id": listed[-1]})

        def do_POST(self):
            if not self.authorized():
                return
            route = self.path.split("?")[0]
            if route not in {"/v1/messages", "/v1/messages/count_tokens"}:
                self.error("Unknown endpoint", 404)
                return
            started = time.monotonic()
            event = None
            try:
                size = int(self.headers.get("content-length", "0"))
                if not 0 < size <= MAX_BODY or self.headers.get("transfer-encoding"):
                    self.error("A bounded Content-Length body is required", 413)
                    return
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ProtocolError("Incomplete request body")
                body = json.loads(raw)
                payload = to_openai(body, env["UPSTREAM_MODEL"], effort, models)
                payload.update(model_options.get(payload["model"], {}))
                if route.endswith("count_tokens"):
                    estimate = max(1, math.ceil(len(json.dumps(payload, ensure_ascii=False)) / 3))
                    self.respond({"input_tokens": estimate}, extra={"x-milp-token-count": "approximate-character-estimate"})
                    return
                invocation = self.headers.get("x-milp-invocation-id", "")
                event = {"request_id": uuid.uuid4().hex, "model": payload["model"],
                         "input_bytes": size, "max_tokens": payload["max_tokens"],
                         "message_count": len(payload["messages"]), "tool_count": len(payload.get("tools", [])),
                         "stream": bool(body.get("stream")), "timeout_seconds": timeout,
                         "upstream_thinking": "disabled" if "thinking" in payload else "provider_default"}
                if re.fullmatch(r"[0-9a-f]{32}", invocation):
                    event["invocation_id"] = invocation
                record({**event, "event": "request_started"})
                if not slots.acquire(blocking=False):
                    self.error("Local bridge is busy; retry later", 503)
                    return
                try:
                    used = {payload["model"]}
                    original_model = payload["model"]
                    failures = set()
                    def switch_route(target, reason):
                        nonlocal payload, event
                        previous = payload["model"]
                        if reason != "route_cooldown":
                            failures.add(previous)
                        record({**event, "event": "route_fallback", "failure_kind": reason,
                                "fallback_model": target, "elapsed_seconds": round(time.monotonic()-started, 3)})
                        used.add(target)
                        payload = to_openai({**body, "model": target}, target, effort, (*models, target))
                        payload.update(model_options[target])
                        event = {k: v for k, v in event.items() if k not in {
                            "failure_kind", "upstream_status", "response_bytes", "stop_reason",
                            "input_tokens", "output_tokens", "reasoning_tokens"}}
                        event.update(model=target, fallback_from=previous, upstream_thinking="disabled")

                    with route_lock:
                        cached = recent_routes.get(original_model)
                    if cached and cached[1] > time.monotonic():
                        switch_route(cached[0], "route_cooldown")
                    rate_retried = invalid_retried = False
                    while True:
                        remaining = timeout - (time.monotonic() - started)
                        if remaining <= 0:
                            raise TimeoutError("Gateway deadline expired")
                        alternatives = []
                        if header_backup:
                            for model in (header_backup, secondary, env["UPSTREAM_MODEL"]):
                                if model in model_options and model not in used and model not in alternatives:
                                    alternatives.append(model)
                        can_switch = bool(alternatives) and remaining > 2
                        attempt_timeout = remaining / (1 + len(alternatives)) if can_switch else remaining
                        event["attempt_timeout_seconds"] = round(attempt_timeout, 3)
                        request = Request(endpoint, data=json.dumps(payload, allow_nan=False).encode(),
                                          headers={"authorization": "Bearer " + env["UPSTREAM_API_KEY"],
                                                   "content-type": "application/json"}, method="POST")
                        event["upstream_phase"] = "waiting_for_headers"
                        try:
                            upstream_response = build_opener(NoRedirect()).open(request, timeout=attempt_timeout)
                        except HTTPError as exc:
                            if exc.code != 429 or rate_retried:
                                raise
                            advised = _retry_after(exc.headers.get("Retry-After"))
                            delay = max(advised or 0, random.uniform(1, 2))
                            if delay + 1 >= timeout - (time.monotonic() - started):
                                raise
                            exc.close()
                            rate_retried = True
                            record({**event, "event": "rate_limit_retry", "upstream_status": 429,
                                    "delay_seconds": round(delay, 3)})
                            time.sleep(delay)
                            continue
                        except (URLError, TimeoutError, socket.timeout) as exc:
                            timed_out = isinstance(getattr(exc, "reason", exc), (TimeoutError, socket.timeout))
                            if timed_out and can_switch and time.monotonic() - started < timeout - 1:
                                switch_route(alternatives[0], "response_header_timeout")
                                continue
                            raise
                        with upstream_response as upstream:
                            event["upstream_status"] = upstream.status
                            event["upstream_phase"] = "reading_response"
                            data = upstream.read(MAX_BODY + 1)
                        event["upstream_phase"] = "response_received"
                        event["response_bytes"] = len(data)
                        if len(data) > MAX_BODY:
                            self.error("Upstream response exceeds local size limit", 502)
                            return
                        response = None
                        try:
                            response = json.loads(data)
                            answer = to_anthropic(response, payload["model"] if payload["model"] != original_model else body["model"])
                        except (ValueError, TypeError, AttributeError):
                            event["failure_kind"] = "invalid_upstream_completion"
                            choices = response.get("choices") if isinstance(response, dict) else None
                            first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
                            message = first.get("message")
                            rejected = (isinstance(response, dict) and "error" in response
                                        or first.get("finish_reason") in ("content_filter", "refusal")
                                        or isinstance(message, dict) and message.get("refusal"))
                            if (not rejected and not invalid_retried and alternatives
                                    and time.monotonic() - started < timeout - 1):
                                # Nothing has been emitted to the client. Discard the
                                # entire malformed response, including partial tools.
                                invalid_retried = True
                                switch_route(alternatives[0], event["failure_kind"])
                                continue
                            self.error("Upstream did not return a supported Chat Completions response", 502)
                            return
                        try:
                            event["stop_reason"] = answer["stop_reason"]
                            for name, count in answer["usage"].items():
                                if type(count) is int and count >= 0:
                                    event[name] = count
                            details = (response.get("usage") or {}).get("completion_tokens_details") or {}
                            reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
                            if type(reasoning) is int and reasoning >= 0:
                                event["reasoning_tokens"] = reasoning
                            usable_output = any(block["type"] == "tool_use" or block.get("text", "").strip()
                                                for block in answer["content"])
                            if usable_output and failures:
                                with route_lock:
                                    for failed in failures | {original_model}:
                                        if failed != payload["model"]:
                                            recent_routes[failed] = (payload["model"], time.monotonic() + 600)
                            if not usable_output and type(reasoning) is int and reasoning > 0:
                                exhausted = (answer["stop_reason"] == "max_tokens"
                                             or answer["usage"]["output_tokens"] >= payload["max_tokens"])
                                event["failure_kind"] = "reasoning_budget_exhausted" if exhausted else "reasoning_only_output"
                                fallback = env["UPSTREAM_MODEL"]
                                remaining = timeout - (time.monotonic() - started)
                                if (len(used) == 1 and fallback not in used and remaining > 1
                                        and model_options.get(fallback) == {"thinking": {"type": "disabled"}}):
                                    switch_route(fallback, event["failure_kind"])
                                    continue
                                self._retryable = False
                                self.error("Upstream returned reasoning without usable text or tools; "
                                           "configure thinking disabled for this model or adjust its output budget", 422)
                                return
                        except (ValueError, TypeError):
                            self.error("Upstream did not return a supported Chat Completions response", 502)
                            return
                        break
                finally:
                    slots.release()
                if body.get("stream"):
                    self.emit_sse(answer)
                else:
                    self.respond(answer)
            except HTTPError as exc:
                if event is not None:
                    event.update(upstream_status=exc.code, failure_kind="upstream_http_error")
                # Preserve permanent upstream rejection instead of disguising it
                # as a retryable 502 and repeatedly paying for the same request.
                status = exc.code if 400 <= exc.code < 500 else 502
                self._retryable = exc.code in {408, 409, 429} or exc.code >= 500
                if exc.code == 429:
                    self._retry_after = _retry_after(exc.headers.get("Retry-After"))
                exc.close()
                self.error(f"Upstream HTTP {exc.code}; inspect gateway configuration locally", status)
            except (URLError, TimeoutError, socket.timeout) as exc:
                timed_out = isinstance(exc, (TimeoutError, socket.timeout)) or (
                    isinstance(exc, URLError) and isinstance(exc.reason, (TimeoutError, socket.timeout)))
                if event is not None:
                    event["failure_kind"] = "upstream_timeout" if timed_out else "upstream_connection_error"
                if timed_out:
                    phase = "reading the response" if event and event.get("upstream_phase") == "reading_response" else "waiting for response headers"
                    self.error(f"Upstream exceeded the local bridge timeout ({timeout:g}s) while {phase}; "
                               "check model-specific thinking and output budget", 504)
                else:
                    self.error("Upstream connection failed; check gateway reachability", 504)
            except ProtocolError as exc:
                self.error(str(exc), 400)
            except (ValueError, TypeError):
                self.error("Invalid request JSON or unsupported upstream response", 400)
            except (BrokenPipeError, ConnectionResetError):
                self._disconnected = True
            except Exception:
                self.error("Local bridge request failed", 500)
            finally:
                if event is not None:
                    record({**event, "event": "request_finished", "elapsed_seconds": round(time.monotonic() - started, 3),
                            "status": getattr(self, "_status", 500), "client_disconnected": getattr(self, "_disconnected", False)})

        def emit_sse(self, message):
            self._status = 200
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.send_header("connection", "close")
            self.end_headers()
            self.close_connection = True

            def event(kind, value):
                self.wfile.write(("event: " + kind + "\ndata: " + json.dumps(value, allow_nan=False) + "\n\n").encode())
                self.wfile.flush()

            initial = {**message, "content": [], "stop_reason": None,
                       "usage": {**message["usage"], "output_tokens": 0}}
            event("message_start", {"type": "message_start", "message": initial})
            for index, block in enumerate(message["content"]):
                if block["type"] == "tool_use":
                    start = {**block, "input": {}}
                    delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
                else:
                    start = {"type": "text", "text": ""}
                    delta = {"type": "text_delta", "text": block["text"]}
                event("content_block_start", {"type": "content_block_start", "index": index, "content_block": start})
                event("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta})
                event("content_block_stop", {"type": "content_block_stop", "index": index})
            event("message_delta", {"type": "message_delta", "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None},
                                    "usage": {"output_tokens": message["usage"]["output_tokens"]}})
            event("message_stop", {"type": "message_stop"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4000)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    try:
        server = make_server(port=args.port, timeout=args.timeout)
    except (ValueError, OSError):
        parser.exit(2, "Bridge configuration invalid or local port unavailable; check gateway environment variables.\n")
    print(f"Local text/tool bridge listening on 127.0.0.1:{server.server_port}; model={MODEL_ALIAS}. "
          "Buffered SSE; approximate token counts; Anthropic effort hints omitted. "
          "Disable Claude extended thinking.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
