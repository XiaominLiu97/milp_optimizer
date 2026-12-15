# EAT 用于 TECCL MILP 与 solver 优化的可行性

调研日期：2026-12-09。范围：阅读 EAT 官方说明、启动源码与本地 TECCL/MILP Lab；未安装或运行 EAT，未测量其性能收益。链接指向 main，后续实验应冻结具体提交。

## 结论

可以使用，最合适的定位是离线优化系统的团队进化层。EAT 的 supervisor 根据实验反馈调整角色、提示词和执行阶段；具体优化由 Claude Code 编程代理完成。它不提供现成 TECCL adapter、MILP 等价性证明器或替代 SCIP 的求解内核。[EAT README](https://github.com/caoshiyi/EAT#how-it-works)

本地已经具备候选生成、真实 SCIP 求解、原模型解验证、参数约束、性能比较及导出基础，因此建议复用这些能力，做一个 EAT 适配层，避免重新构建整套系统。

## 本地能力与接入位置

| 优化方向 | 已有入口 | 建议 EAT 的职责 |
|---|---|---|
| MILP formulation | `model.py`、`mapping.py` | 搜索消元、界收紧、有效不等式；提交适用条件、双向解映射与代码 |
| SCIP 参数 | `settings.json`、`milp_lab/ldst.py` | 根据求解日志提出稀疏参数试验，复用既有白名单与版本检查 |
| Solver 策略 | `solver.py:configure`、`milp_lab/solver_policy.py` | 搜索合法 warm start，以及受限 cut_score/branch_score 策略 |
| 团队编排 | `teams/topology-optimization.json` | 根据停滞原因改变角色及阶段，替代或增强固定团队编排 |
| 评测验收 | `milp_lab/runner.py`、`worker.py`、`evaluation.py` | 作为不可变外部工具调用，不能由提案代理改写 |

依据：[模型契约](model-contract.md)、[LDST 说明](ldst.md)、[现有策略编译器](../milp_lab/solver_policy.py)、[worker](../milp_lab/worker.py)、[比较逻辑](../milp_lab/evaluation.py)。能力存在不代表任意候选都更快。

当前 `solver_policy.py` 保持原生 SCIP 分支动作，只让候选评分函数排序合法分支候选和可选割；它不是生成任意分支剪枝逻辑。该路径适合作为初期搜索边界。编译后的 solver.py 会替换原 configure 钩子，不会自动合并已有热启动逻辑，组合实验需要显式处理。

TE-CCL 原项目还有调度器层的迭代时隙搜索。固定时隙 MILP 更快不必然代表整个调度过程更快，应在最终验收增加原调度器端到端回放。[本地 SCIP 运行说明](../../TE-CCL-main/README_SCIP.md)、[调度器](../../TE-CCL-main/teccl/scheduler.py)

## 建议集成方案（尚未实现）

```text
EAT supervisor：读训练反馈，调整角色、提示词与阶段
  -> 候选代理：MILP 重构 / 参数 / 求解策略
  -> 候选目录：model.py + mapping.py + settings.json + solver.py
  -> 固定评测服务：原模型检查 + SCIP 配对测量
  -> 训练分数和失败原因返回 supervisor
  -> 冻结候选 -> 独立验证及最终留出测试 -> 既有 bundle 导出
```

EAT 的标准自定义任务接口是 `eat/task.md`、`eat/eval.sh`、可选 `eat/env.sh`。评测输出 `SCORE: <x>`，数值越大越好。需要新增包装器把现有逐实例结果转换为这一接口。[官方任务契约](https://github.com/caoshiyi/EAT/blob/main/SKILL.md)

建议第一版：保留 EAT 原生团队执行器，代理只修改独立候选目录，eval 包装器调用现有 MILP Lab runner/worker/comparator。不要把整个现有多轮 optimize 再套进每轮 EAT，避免重复的 LLM 搜索循环和不透明预算。另一条后续路线是仅移植 EAT supervisor 思路，让其输出本地团队 JSON；这需要配置格式转换和执行权限校验，属于自建集成，不是现成支持。

## 分数与正确性边界

1. 先确定任务：缩短在相同最优性要求下的求解耗时。不能把降低通信调度目标值和降低计算时间混成一个分数。
2. 初期选择基线能稳定证明最优的训练实例。所有候选通过原模型变量映射、约束与目标检查后，才比较端到端时间。参考已实现的 0.1 秒平移几何平均耗时比；正确性或最优性要求未通过返回 0。
3. 固定 Gap、容差、线程、随机种子和时间预算；MILP 性能测试串行，避免多个代理同时跑 benchmark 争用 CPU。对基线重复测量确认噪声。
4. 保留逐实例状态、上下界、Gap、建模/求解/校验成本和退步情况。基线超时而候选完成不能用“时限/候选时间”充当精确实测加速比。现有 comparator 已区分 selection_score 与完整证明样本的 speedup，包装器不能混淆二者。
5. 模型重构需要原解到新解和新解到原解两个方向的论证。仅证明候选解在原模型可行，无法排除候选错误删去了更好的解。有限实例最优值一致也不是全域等价证明。
6. EAT 每轮看到的分数属于训练反馈。最终测试不能出现在该循环中；也不能把完整工作目录里的历史测试报告暴露给代理后仍宣称严格留出。使用精简任务目录和受保护的外部评测数据。

本地已有具体反例：复制交换机的 `max(outgoing)<=buffer` 不可替换成 `sum(outgoing)<=buffer`；后者会错误删除合法复制。EAT 重组团队不能替代这类语义检查。[精确 MILP 方法论](exact-milp-methodology.md)

当前训练 Mesh、验证 DGX1、测试 DGX2 的划分只有每组 3 个实例；足以作流程起点，不足以支撑广泛泛化结论。数据说明还标记了重复实验的边界，应为正式 EAT 对照实验冻结新的实例协议。[拓扑划分说明](topology-split.md)

## 工程差距

- 官方要求 Linux、Claude Code、git、tmux、Python 3.11+。本地文档记录的 SCIP 环境为 WSL/Python 3.10，因此应独立检查 EAT 的解释器环境；可以让 EAT 与 SCIP worker 使用不同解释器，无需盲目升级现有求解环境。[EAT SKILL](https://github.com/caoshiyi/EAT/blob/main/SKILL.md)、[本地 README](../README.md)
- `git -C D:/teccl/claude-milp-lab status --short` 本次返回非 Git 仓库。EAT 启动要求 Git 根目录，循环会 `git add -A` 并提交，适合准备独立、精简的实验仓库，而非直接指向整个工作区。[启动源码](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_stateless.sh)
- EAT 启动脚本清除 `ANTHROPIC_API_KEY`，官方认证路线是 Claude 登录或 OAuth token。本地现有网关桥接不能据此认定可直接复用；需检查完整启动链的环境变量处理、模型名和费用记录。尚未进行认证连通测试。[启动源码](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_stateless.sh)
- 原生运行使用 `--dangerously-skip-permissions`。现有 Lab 的结构化文件白名单不会自动约束 EAT 的 shell 编程代理；落地时需用隔离的工作目录、只读参考与评测挂载，必要时使用官方 cleanroom 路线。仅在 task.md 写“禁止修改”不构成系统级保护。[官方 cleanroom 说明](https://github.com/caoshiyi/EAT#clean-room-runs)
- 费用由 Claude 输出的 cost 字段累计；外部网关价格未必一致。预算检查不是每次调用前的硬额度封锁，不能将其当作账单硬上限。[启动源码](https://github.com/caoshiyi/EAT/blob/main/agent_team/launch_stateless.sh)

## 如何判断是否值得采用

先做固定预算对照：现有固定团队与 EAT 动态团队使用相同候选接口、起始模型、训练实例、模型服务、求解预算和验收规则。记录 LLM 费用、总实验耗时、有效候选数量、冻结候选在留出数据的性能和退步比例。

推荐顺序：先固定 MILP，搜索 SCIP 参数；再固定 solver 配置，搜索单类可证明模型变换；最后组合及探索分支/割策略。EAT 的价值应由它是否减少无效试验、找到现有流程遗漏的方案来证明，不能用其 GPU/机器人示例推断 TECCL 的提速倍数。

此次仅完成适用性调研，不涉及 EAT 安装、付费调用、源码改造或基准运行。

补充源码核查：两个启动脚本都会清除 API key；评测命令失败退出码会被 `|| true` 吸收，因此包装器必须显式产生失败结果，不能依赖主循环自动停止。核心启动链未见 GPU 硬依赖，CPU MILP 接入在结构上可行，但尚未实测。详见[独立官方源码核实记录](../../EAT-source-research.md)。
