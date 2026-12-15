"""Prepare an authenticated local LiteLLM bridge without persisting credentials."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


MODEL_ALIAS = "milp-agent"


def gateway_config(environ: dict[str, str] | None = None) -> dict:
    """Return a YAML-compatible mapping for an OpenAI Chat Completions upstream.

    LiteLLM's custom_openai provider uses the Chat Completions translation path.
    Its openai provider may instead use Responses, which chat-only gateways lack.
    Secret values are validated for presence, but never embedded in the result.
    """
    env = os.environ if environ is None else environ
    required = ("UPSTREAM_BASE_URL", "UPSTREAM_MODEL", "UPSTREAM_API_KEY", "MILP_GATEWAY_KEY")
    missing = [key for key in required if not env.get(key, "").strip()]
    if missing:
        raise ValueError("Set environment variables: " + ", ".join(missing))
    parts = urlsplit(env["UPSTREAM_BASE_URL"])
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("UPSTREAM_BASE_URL must be an HTTP(S) base URL without embedded credentials")
    if parts.query or parts.fragment:
        raise ValueError("UPSTREAM_BASE_URL must not contain query parameters or a fragment")
    if parts.path.rstrip("/").endswith(("/chat/completions", "/responses", "/messages")):
        raise ValueError("UPSTREAM_BASE_URL is the API base (usually ending /v1), not a completion endpoint")
    model = env["UPSTREAM_MODEL"].strip()
    if any(ord(c) < 32 for c in model):
        raise ValueError("UPSTREAM_MODEL must not contain control characters")
    if not env["MILP_GATEWAY_KEY"].startswith("sk-") or len(env["MILP_GATEWAY_KEY"]) < 20:
        raise ValueError("MILP_GATEWAY_KEY must start with sk- and contain at least 20 characters")
    return {
        "model_list": [{
            "model_name": MODEL_ALIAS,
            "litellm_params": {
                "model": "custom_openai/" + model,
                "api_base": "os.environ/UPSTREAM_BASE_URL",
                "api_key": "os.environ/UPSTREAM_API_KEY",
            },
        }],
        "general_settings": {"master_key": "os.environ/MILP_GATEWAY_KEY"},
        "litellm_settings": {"drop_params": True, "set_verbose": False, "request_timeout": 180},
    }


def prepare_gateway(output: Path) -> Path:
    """Write JSON (valid YAML) to output; LiteLLM accepts it as its YAML config."""
    config = gateway_config()
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".local/gateway.yaml"))
    args = parser.parse_args()
    try:
        path = prepare_gateway(args.output)
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    print(f"Wrote credential-free LiteLLM config: {path}")
    print(f'Run: litellm --config "{path}" --host 127.0.0.1 --port 4000')
    print("Claude environment: ANTHROPIC_BASE_URL=http://127.0.0.1:4000; "
          "ANTHROPIC_API_KEY=<MILP_GATEWAY_KEY>; ANTHROPIC_MODEL=milp-agent")


if __name__ == "__main__":
    main()
