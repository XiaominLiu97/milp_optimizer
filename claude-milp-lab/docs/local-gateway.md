# Windows local gateway profile

From the project directory, configure the upstream once:

```powershell
.\set-gateway-profile.ps1 -BaseUrl 'https://your-gateway.example/v1' -Model 'your-model-id'
```

The command requests the API key through a hidden secure prompt. It saves only the Windows DPAPI ciphertext in `.local/gateway-key.dpapi`; `.local/gateway-profile.json` contains the nonsecret API base URL, model, WSL distribution, and local ports. The existing `.gitignore` excludes `.local/`. DPAPI binds this credential to the current Windows user and machine. To change or move the credential, configure it again. Do not place keys in a CLI argument, environment example, agent prompt, or team JSON.

Start the bridge and interactive Studio together in the background:

```powershell
.\start-studio.ps1
```

This opens a hidden, independent PowerShell process and waits up to 45 seconds for Studio's local API. Repeated calls reuse a healthy server; concurrent launches are serialized. Startup logs are written to `.local/studio-background.stdout.log` and `.local/studio-background.stderr.log`, and `.local/studio-background.json` records the background PID and start time without credentials. If startup fails, inspect these logs and run the command again. Local readiness does not make a paid upstream model call. Closing the launching terminal does not stop this background process. Run the command again after a Windows restart or WSL shutdown; this does not install a boot service.

For foreground troubleshooting, keep the terminal open while running:

```powershell
.\run-gateway.ps1
```

Both servers bind to `127.0.0.1`. The bridge defaults to port `4000`, Studio to `8765`; visit the Studio URL printed by the launcher. In foreground mode, Ctrl+C stops both servers and Studio's running jobs. WSL uses the project's `.venv-linux/bin/python` and native `.tools/claude` installation. Change `distribution` in the profile if needed.

Test actual Claude Code through the configured gateway:

```powershell
.\run-gateway.ps1 smoke
```

This runs the real `ClaudeBackend`, with a 60-second call deadline and a three-turn limit. It checks structured output and prints a small JSON status plus numeric usage when available. It does not run a MILP or claim a speedup. This is a live gateway call and consumes the provider's normal tokens. Model-generated text and credentials are excluded from the status output.

Headless Claude Code commands are also supported:

```powershell
.\run-gateway.ps1 -Mode claude -ClaudeArguments @('-p', 'Reply with a short greeting')
```

The `claude` mode requires `-p` / `--print`, has a 180-second limit, and caps displayed stdout/stderr at 50,000 characters each. Its stdin is reserved for secure startup, so this mode is not an interactive terminal or a piped-prompt interface. Use Studio for interactive agent editing and runs. CLI arguments are visible to the operating system: never put credentials in the prompt.

The PowerShell launcher decrypts locally and passes the bootstrap to WSL over stdin. The upstream key remains in the Python bridge's private configuration and is never exported to Studio jobs or Claude Code. Each launch generates a new local bridge credential; Claude receives only that local credential. Startup forces `MAX_THINKING_TOKENS=0`, the `milp-agent` alias and local Anthropic base URL, and disables nonessential Claude telemetry/background traffic. Secrets still exist in process memory while running; DPAPI is storage protection, not isolation from software running as the same user.

For model selectors, add a `models` array of verified model IDs to the nonsecret profile. The local `milp-agent` alias always routes to `model`; an explicit model ID must be in `models`. Unknown IDs are rejected, and every model uses the same configured upstream endpoint. The bridge's authenticated `/v1/models` lists the alias plus this allowlist. An omitted allowlist preserves alias-only routing. An optional `reasoning_effort` value opts into the provider's corresponding OpenAI field; otherwise Anthropic thinking/effort hints are omitted.

This is the existing minimal text-and-tools bridge. It buffers upstream output before emitting SSE, approximates token counts, and rejects unsupported image/PDF/thinking blocks. Gateway model availability does not establish that every listed model supports the tool/schema behavior required by Claude Code; run a live smoke check for the intended model before starting a longer optimization run.

## DeepSeek full-context compatibility

`MAX_THINKING_TOKENS=0` controls Claude Code's request format; it does not automatically disable an upstream provider's default reasoning. On this gateway, the original AllGather diagnostic timed out with `deepseek-v4-flash`. The same context completed with explicit upstream `thinking: {type: disabled}`. The local profile now includes this exact model-specific override:

```json
"model_options": {
  "deepseek-v4-flash": {"thinking": {"type": "disabled"}},
  "deepseek-v4-pro": {"thinking": {"type": "disabled"}},
  "kimi-k2.7-code": {"thinking": {"type": "disabled"}}
}
```

Only this exact option is accepted, and only for configured model IDs. The two additional overrides address provider-default reasoning in the selected Kimi model and the DeepSeek Pro model used by the failed formulation run. Other models keep their provider defaults. Restart the launcher after changing the profile. A short connectivity check is insufficient to establish full-context model compatibility.

If a model consumes tokens on reasoning but produces no usable text or tool call, the bridge can switch once to the configured default thinking-disabled model. For response-header timeouts, configure `header_timeout_fallback_model` and optionally `header_timeout_secondary_model`. The bridge divides the remaining time among the current model and the unused, thinking-disabled routes in priority order (first backup, second backup, configured default). Each attempt uses the same endpoint. An already tried model cannot be chosen again as a fallback. A response-body timeout does not replay the request. A timeout may leave the original request running upstream and consuming tokens.
 
If the bridge receives an unparseable completion (for example, incomplete tool arguments), it discards the entire buffered response. With time and an unused configured standby available, it retries once on that standby before returning 502. Explicit provider error envelopes, content filters and refusals are excluded from this recovery. The log records `invalid_upstream_completion`. A synthetic long-context smoke test can be run with `./run-gateway.ps1 -Mode smoke -SmokeContextKiB 200`.

After a successful failover, requests for the failing model use the successful replacement for ten minutes. The originally selected model is eligible again after cooldown. The bridge logs route changes, failure phase and attempt budgets without logging prompts or credentials. The setting takes effect when the gateway launcher restarts.

Disabling thinking is not a guarantee against timeout: the full DeepSeek Pro formulation replay still exceeded the 300-second bridge limit. The subsequent Kimi run returned its formulation and MILP-Evo proposals successfully. Context deduplication and formulation-only exact source edits reduce input/output volume; they do not establish performance or compatibility for every provider/model. Model selection is never silently changed.

Agent output defaults are 4096 tokens for diagnosis/tuning/review/report, 8192 for solver code, and 32768 for full formulation replacements. `claude.max_output_tokens` can override this. `claude.max_retries` defaults to 0; permanent provider 4xx errors are preserved rather than converted into retryable 502 errors. Claude Code may still perform an immediate compatibility retry; all calls remain bounded by the agent deadline.

`.local/bridge-requests.jsonl` records model, invocation ID, output budget, elapsed time, HTTP status and available token counts. It never records prompts, response bodies, headers or credentials. Per-agent `call_status.json` records the actual deadline, budgets and outcome, including failures. The invocation ID joins the two records.


## Request and agent time budgets

For upstream HTTP 429 the bridge waits for the provider's `Retry-After` (seconds or an HTTP date) before retrying the same model and payload. It waits at least 1–2 seconds with jitter if the header is missing or short. Only one such retry is allowed per bridge request, including after a model fallback. If time is insufficient or the retry is also rate-limited, the caller receives 429 and any valid remaining retry hint from that response. The metadata event `rate_limit_retry` records the delay. This cannot resolve exhausted provider quotas.

The nonsecret gateway profile accepts `request_timeout_seconds` within (0, 600], default 120 seconds. It controls one upstream HTTP request. Restart the launcher after changing it. The current machine uses 300 seconds, allowing more time for complete formulation files.

Studio's `claude.timeout_seconds` controls the entire agent process, including all requests and local work. The current saved design uses 360 seconds. Claude Code's HTTP client timeout now follows this overall budget (one second less, capped at 600 seconds), rather than silently imposing a fixed 125-second cap. The smaller active limit wins. No extra Claude CLI retry is added; `call_status.json` records `api_timeout_ms` alongside the process deadline, and the bridge request log records the upstream request limit.
