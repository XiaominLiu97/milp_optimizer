# Claude Code 与 OpenAI 兼容 gateway

本项目的 agent 内核是实际的 `claude -p` 进程。Python 编排器为不同角色启动独立会话，传入模型、训练实例与实验反馈，接收结构化提案。生产求解包不需要 Claude Code 或 gateway。

你的上游只提供 OpenAI 兼容接口，因此连接链路为：

```text
Python orchestrator → Claude Code CLI → localhost bridge /v1/messages
                    → upstream /v1/chat/completions
```

协议适配不保证任意模型都能完成 Claude Code 工具循环。上游至少需要可靠的文本、流式输出和工具调用能力；结构化提案能力需要实测。本地已测试配置生成，并使用真实 Claude Code CLI 与 localhost 模拟 Anthropic 服务验证了无文件工具条件下的 StructuredOutput 协议；本机已用实际网关验证默认 kimi-k2.7-code 的 Claude Code 结构化调用，其他模型需分别验证。便捷启动方式见 [本地网关启动器](local-gateway.md)。

## 推荐：本项目内置桥接器（无需额外依赖）

已准备好的 WSL 环境可以直接运行。以下命令在 **WSL 终端**执行，先替换 URL 和模型名，再通过隐藏输入提供上游 key：

```bash
cd /mnt/d/teccl/claude-milp-lab
export UPSTREAM_BASE_URL='https://your-gateway.example/v1'
export UPSTREAM_MODEL='your-tool-capable-model-id'
read -rsp 'Upstream API key: ' UPSTREAM_API_KEY
export UPSTREAM_API_KEY
export MILP_GATEWAY_KEY="sk-$(.venv-linux/bin/python -c 'import secrets; print(secrets.token_hex(24))')"
export ANTHROPIC_BASE_URL='http://127.0.0.1:4000'
export ANTHROPIC_API_KEY="$MILP_GATEWAY_KEY"
export ANTHROPIC_MODEL='milp-agent'
unset ANTHROPIC_AUTH_TOKEN
export MAX_THINKING_TOKENS=0
mkdir -p .local
.venv-linux/bin/python -m milp_lab.bridge --port 4000 > .local/bridge.log 2>&1 &
bridge_pid=$!
.venv-linux/bin/python -m milp_lab optimize --project examples/facility --config config.example.json
kill "$bridge_pid"
```

优化调用会计费；只想检查依赖时用 `doctor`，不调用真实 API 的完整演示用 `demo`。生产求解包不需要桥接服务。

内置桥接面向这个系统的文本和工具调用：上游使用非流式 Chat Completions，下游可返回符合 Anthropic 格式的 SSE；不承诺逐 token 实时流。图片、PDF、服务端工具等未支持的内容会被拒绝。token count 若使用估算，只用于兼容客户端，不能用于计费或精确上下文容量判断。需要完整供应商协议兼容时使用下方 LiteLLM 方案。

内置桥接默认不转发 Anthropic 的 effort 推理配置，且不支持 extended thinking 内容块。若上游明确支持 OpenAI `reasoning_effort`，可单独设置 `UPSTREAM_REASONING_EFFORT`（none/minimal/low/medium/high/xhigh）。它使用 `max_tokens` 字段；只接受 `max_completion_tokens` 的上游需要进一步适配。

## 可选：LiteLLM 安装

在独立虚拟环境安装本项目和可选 bridge 依赖，并按照 [Claude Code 官方安装文档](https://code.claude.com/docs/en/setup)安装当前原生 CLI。Windows 请使用 `claude.exe`，本项目不通过 shell 执行 `.cmd` 包装器。先确认 `claude --version` 和 `claude --help` 支持 `--bare`、`--json-schema`、`--no-session-persistence`。

```powershell
python -m pip install 'litellm[proxy]'
claude --version
```

首次互通验证后，应固定已验证的 Claude Code 与 LiteLLM 版本；当前配置不声称对历史版本兼容。

## 设置 gateway

以下命令在本地终端执行。不要把真实 key 发进聊天、提交到 Git 或填入 `lab.json`。示例通过隐藏输入读取密钥，仅写入当前进程环境；本项目不会自动加载 `.env`。

```powershell
$env:UPSTREAM_BASE_URL = 'https://your-gateway.example/v1'
$env:UPSTREAM_MODEL = 'your-upstream-model-name'
$secureKey = Read-Host 'Upstream API key' -AsSecureString
$env:UPSTREAM_API_KEY = [System.Net.NetworkCredential]::new('', $secureKey).Password
$env:MILP_GATEWAY_KEY = 'sk-' + [guid]::NewGuid().ToString('N')
python -m milp_lab.gateway --output .local/gateway.yaml
litellm --config .local/gateway.yaml --host 127.0.0.1 --port 4000
```

`UPSTREAM_BASE_URL` 是完整 API base，一般以 `/v1` 结尾；不要追加 `/chat/completions`。生成配置只保留 `os.environ/...` 密钥引用。`UPSTREAM_MODEL` 会写入配置，但真实密钥不会写入。重新生成配置才能更新上游模型名。默认仅监听 loopback，且要求本地 bridge key。

Linux/WSL 对应变量用 `export NAME=value`，读取 key 可用 `read -rs UPSTREAM_API_KEY; export UPSTREAM_API_KEY`。启动 proxy 的 shell 必须继承这四个变量。不要把 Windows 虚拟环境解释器与 WSL 路径混用。

在另一个终端中为编排器设置以下变量（bridge key 填上一个终端中生成的值，可用隐藏输入；不要打印它）：

```powershell
$env:ANTHROPIC_BASE_URL = 'http://127.0.0.1:4000'
$localKey = Read-Host 'Local bridge key' -AsSecureString
$env:ANTHROPIC_API_KEY = [System.Net.NetworkCredential]::new('', $localKey).Password
$env:ANTHROPIC_MODEL = 'milp-agent'
Remove-Item Env:ANTHROPIC_AUTH_TOKEN -ErrorAction SilentlyContinue
```

若需要方便地在同一环境启动代理与编排器，可以先设置所有变量并将 `ANTHROPIC_API_KEY` 赋值为 `$env:MILP_GATEWAY_KEY`，再打开一个继承环境的终端运行其中一个进程。不要将两个不同身份的 Anthropic key/token 同时保留。

`--bare` 采用显式 API 凭据，不依赖 Claude 订阅登录。直接连接 Anthropic 格式 gateway 时跳过 LiteLLM，设置 gateway 的 `ANTHROPIC_BASE_URL` 和它要求的凭据即可。项目不会在连接失败时自动切换到其他供应商。

## 首次验证

首先在配置好 `ANTHROPIC_*` 的终端运行项目的 `doctor` 命令检查 Python、SCIP、Claude CLI。随后通过项目的 live/Claude 后端执行小型示例，确认能得到 `structured_output`。该过程会调用上游并计费；offline/demo 后端不会请求 API。

只有正确返回 schema 和 tool-use 结果，才能验证真实 agent 循环。收到普通文本“你好”不能证明工具调用兼容。若 Claude Code 输出 `error_max_turns` 或缺少 `structured_output`，本项目会拒绝提案，不把无效文本当代码执行。

开发者可独立重跑不调用真实模型的 CLI 协议测试：

```bash
MILP_TEST_CLAUDE="$PWD/.tools/claude" .venv-linux/bin/python -m unittest discover -s tests -p test_cli_protocol.py -v
```

该测试用临时本地 HTTP 服务返回固定 tool-use/SSE 消息，检查 CLI 确实注入 `StructuredOutput`，且不暴露文件、搜索或 shell 工具。它验证协议集成，不衡量 LLM 能力或 LiteLLM 上游兼容性。

## 参数与限制

`claude` 后端配置项：

| 字段 | 默认值 | 含义 |
|---|---|---|
| `executable` | `CLAUDE_EXECUTABLE`，否则 `claude` | CLI 文件名或绝对路径；默认名称在 PATH 中找不到时使用项目 `.tools/claude`（Windows 为 `.tools/claude.exe`） |
| `model` | `ANTHROPIC_MODEL` | bridge 别名，例如 `milp-agent` |
| `timeout_seconds` | `180` | 单次 agent 调用超时，终止整个进程树 |
| `max_turns` | `8` | 单次 agent 的最大轮数 |
| `max_budget_usd` | 不设置 | 可选 Claude CLI 费用估计上限 |

每次调用禁用文件和 shell 等普通工具，仅处理编排器提供的模型与实验上下文，避免读取相邻目录中的 holdout 数据；Claude Code 自行注入内部 `StructuredOutput` 来返回结构化结果。由编排器检查提案路径和角色权限后落盘。使用 bare 模式，禁用普通配置源及 MCP 自动加载，不使用跳过权限选项。这是工具权限限制，不是针对恶意 Python 的 OS 沙箱。涉及不可信代码的真实部署仍需进程/容器隔离。

费用上限是 Claude CLI 的估算，可能不匹配自定义 gateway 价格，也不是账单硬上限；需要硬上限时在 gateway 侧配置。后端不保存原始 CLI 输出，错误信息会移除已知环境密钥和常见认证头；实验记录仍可能含业务模型和训练实例，应按业务数据管理。

## 为什么使用 `custom_openai/`

当前 LiteLLM 文档区分两条转换路径：`openai/` 可能转到 Responses API；`custom_openai/` 转到 Chat Completions。本项目使用后者，避免只有 `/chat/completions` 的 gateway 收到不支持的 `/responses` 请求。不要为上游声明原生 `/v1/messages` passthrough，因为用户 gateway 不提供该接口。

参考：

- [Claude Code 程序化调用](https://code.claude.com/docs/en/headless)
- [Claude Code CLI 参数](https://code.claude.com/docs/en/cli-reference)
- [LiteLLM Anthropic Messages 转换](https://docs.litellm.ai/docs/anthropic_unified)
- [LiteLLM provider 路径与 native passthrough](https://docs.litellm.ai/docs/anthropic_unified/native_passthrough)
- [LiteLLM 配置与环境引用](https://docs.litellm.ai/docs/proxy/configs)

资料核对日期：2026-12-07。真实 gateway 的认证头、模型能力与具体依赖版本仍需在接入时验证。
