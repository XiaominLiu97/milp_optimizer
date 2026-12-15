# EAT 官方源码核实：TE-CCL / MILP 接入

核实日期：2026-12-09。只读查看官方 main 分支的 README、SKILL.md、两个启动脚本；未安装、未运行实验，未核实任何实际加速效果。main 会变化，下述链接不是固定提交快照。

## 结论

EAT（Evolving Agent Teams）是由 supervisor 反复设计编码代理团队、运行固定评测、根据结果调整团队的外层优化框架。它可优化一般程序；README 的 GPU kernel 和机器人策略属于实例，不构成只能优化 GPU 的限制。它不是 MILP 求解器，也没有在已读源码中提供 Gurobi / PySCIPOpt 专用适配器。[官方 README](https://github.com/caoshiyi/EAT#how-it-works)

**工程判断：可用作现有 MILP 实验平台的外层候选生成与团队调度器，但需要接入已有评测器；不能据此声称能加速 TE-CCL。** 建模、参数或策略修改的边界由任务规则与允许修改的文件决定。可以授权代理编辑 Python 模型、solver 配置或受限策略文件；其合法性、等价性和收益必须由本地评测检验。官方接口只是任务规则与 shell 评测，未包含 MILP 专有正确性判据。[任务接口](https://github.com/caoshiyi/EAT/blob/main/SKILL.md#2b-the-users-own-repository)

## 已核实接入接口

- `eat/task.md` 指定目标、可改文件、禁止修改的评测/数据及资源限制；`eat/eval.sh` 输出 `SCORE: <x>`，越大越好，正确性失败应为 0；可选 `eat/env.sh` 配置环境。适合将已有 evaluation/worker 的结果转换为一个分数，并保留原始性能指标。[官方技能](https://github.com/caoshiyi/EAT/blob/main/SKILL.md)
- supervisor 输出角色、提示词、阶段与超时；同阶段并行、阶段间串行。团队直接调用 `claude --print`，完成后统一运行 `EVAL_CMD`（默认 `bash eat/eval.sh`）。因此接入点是命令/文件协议，不是 Python optimizer callback。[团队启动源码](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_team.sh)

## 额外阻碍与边界

**认证与网关。** `launch_stateless.sh` 第 28 行和 `launch_team.sh` 第 11 行均执行 `unset ANTHROPIC_API_KEY`。前者稍后 source `eat/env.sh`，后者再次清除变量，因此仅在 env.sh 恢复该 key 不能保证团队代理获得它。依赖这个环境变量认证的网关不能直接照搬默认流程。文档明确要求 Claude 登录态或 `CLAUDE_CODE_OAUTH_TOKEN`。脚本未据此证明所有网关不兼容：其他 token、base URL、模型映射仍取决于 Claude CLI 和网关，须单独验证。模型变量控制 CLI 的 model 参数，不能当作通用 OpenAI API 后端支持。[supervisor 脚本](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_stateless.sh#L27)、[团队脚本](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_team.sh#L10)、[认证要求](https://github.com/caoshiyi/EAT/blob/main/SKILL.md#1-check-the-machine)

**系统与 Python。** 官方要求 Linux、Claude、git、tmux、Python 3.11+。团队脚本使用 Bash、GNU timeout 和 `/proc/*/environ` 清理残留进程。当前 Windows/PowerShell 工作区不能被认定为原生兼容环境；建议 Linux/WSL 运行并核对求解器安装。Python 3.11+ 是官方运行要求，不是本次实测得到的最低版本。[系统要求](https://github.com/caoshiyi/EAT/blob/main/SKILL.md#1-check-the-machine)、[进程清理](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_team.sh#L70)

**GPU 可省的判断。** 已读两个核心启动脚本没有强制检测 GPU、CUDA 或调用 GPU 运算；评测是任意 shell 命令。因此 CPU MILP 任务在核心编排层没有 GPU 硬依赖。此为源码推断，尚未做 CPU-only 运行验证；Gym 任务自身的硬件要求不能一并免除。[主启动脚本](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_stateless.sh)、[评测执行](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_team.sh#L100)

**评测隔离。** 团队使用 `--dangerously-skip-permissions`；常规启动中的文件修改禁令主要来自任务提示，不能等同于操作系统只读隔离。官方 clean-room 使用 bubblewrap，并将网络限定到 Anthropic API，所以其默认网络方案也不能直接承诺兼容第三方网关。正式接入应保护现有评测与基准数据。[团队权限](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_team.sh#L56)、[clean-room 说明](https://github.com/caoshiyi/EAT#clean-room-runs)

**失败与预算不是硬保证。** 团队脚本对 eval 命令使用 `|| true`，所以评测失败必须由适配层可靠转成失败结果，不能依赖主循环因退出码停止。agent 超时仅在 `AGENT_TIMEOUT_ENFORCE=1` 时启用；成本从 Claude JSON 的 `total_cost_usd` 汇总，而预算在阶段性检查点检查。这不是求解器墙钟时间或自定义网关账单的硬上限。[团队评测/成本源码](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_team.sh#L100)、[超时开关](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_team.sh#L33)、[预算检查](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_stateless.sh#L93)

## 对本地实验平台的建议（工程判断）

保留既有正确性检查、公平计时、数据划分和 worker 隔离；只给 EAT 一个受控候选提交接口与一个返回分数的 eval 包装。先限制为 solver 参数或已有策略 DSL，再考虑模型结构改造。目标指标应明确是否包含 Python 建模时间、求解时间和超时惩罚，并验证目标值/可行性；否则代理可能优化到与实际需求不同的指标。上述是接入建议，不是 EAT 原生提供的 MILP 功能。
