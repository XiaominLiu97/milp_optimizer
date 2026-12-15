# Claude MILP Lab

[延迟加载复核](runs/evolution/20261214-111524-43ad8e/deferred/report.md) 在 14 个测试场景中有 13 个快于 v2。使用 `./run-evolution-solver.ps1 -Deferred -InputFile examples/joint-mesh.json` 选择该版本。主实验的双机箱 NDv2 限时，常规入口对该尺寸保留 v2。

**TE-CCL 自主算子演化 v4**　[代码演化与验证](docs/evolution-v4.md) · [实时看板](evolution-dashboard.html) · [本次配对实测](runs/evolution/20261214-111524-43ad8e/report.md)。运行 `./run-evolution-team.ps1 -Generations 2` 从训练反馈改写事件传播、割分离和瓶颈分支代码，同时评估稀疏库存模型。使用 `./run-evolution-solver.ps1 -InputFile examples/joint-new.json` 离线单次求解。

**TE-CCL 结构算子 v3**　[设计与复现](docs/operators-v3.md) · [实时实验台](operators-dashboard.html) · [两轮实测快照](runs/operators/20261214-105446-b9d279/dashboard.html)。用 `./run-operator-team.ps1` 调用 Claude Code，离线生成五类 SCIP 算子程序并交叉评估 MILP。用 `./run-operator-solver.ps1 -InputFile examples/joint-new.json` 单次求解。当前两轮研究候选未达标，默认沿用 v2。

TE-CCL 联合优化入口见 [v2 设计与命令](docs/joint-v2.md)。运行 `./run-joint-team.ps1` 离线训练，打开 [联合看板](joint-dashboard.html) 跟踪 Claude Code 和 SCIP。新输入可用 `./run-joint-solver.ps1 -InputFile examples/joint-new.json` 单次求解。此入口独立于下方历史版本。

[Claude Code 实际运行](runs/joint/20261214-103205-fdb6ae/dashboard.html) · [最终联合评测](runs/joint/20261214-104331-872941/report.md) · [输入示例](examples/joint-mesh.json)

以 **Claude Code CLI** 为内核的离线 multi-agent 原型：输入参数化 PySCIPOpt 模型，搜索 formulation、SCIP 配置和专用求解代码，输出无需 LLM 的生产求解包。

这是一套可执行实验系统，**不保证任意 MILP 都有加速**。没有通过正确性和性能门槛的候选会被淘汰，最终保留原模型。有限实例验证和 agent 审查不等于模型族等价性的数学证明。

新增 [TECCL 精确优化团队](docs/exact-team.md)：整合投影消元、双向解映射、SCIP 参数消融和热启动生命周期，六个角色分别执行完整流程。使用 `./run-exact-team.ps1` 运行真实 Claude Code + SCIP 的有界验收，或 `-Full` 运行多轮、多种子实验。

**当前默认按拓扑划分数据集**：训练 Mesh、验证 DGX1、测试 DGX2，每组 3 个实例；不使用旧候选种子。[划分协议与数据边界](docs/topology-split.md)。旧运行保留原始数据划分，不作为跨拓扑结果。

查看优化过程：运行 `./start-exact-monitor.ps1`，打开 [TECCL 优化控制台](http://127.0.0.1:8780/)。自动收录 `runs/exact-team/` 的真实历史与新实验，每 3 秒更新六个角色状态、调用输出、训练/验证/测试对照、事件、代码差异和 SCIP 日志。页面可以使用现有网关启动一次有界实验；单纯打开或刷新页面不会调用模型。它使用独立本机服务，不影响现有 Studio。详见 [控制台说明](docs/exact-monitor.md)。

## Agent Team Studio 可视化界面

已配置网关时，在项目目录运行 `./start-studio.ps1`，打开 <http://127.0.0.1:8765/>。它在独立的隐藏后台进程中同时启动本地桥接和 Studio，等待服务就绪后返回；重复执行会复用已运行的服务。关闭启动终端后仍可使用，重启电脑或停止 WSL 后需再次执行。直接支持 Live。无凭据的离线演示仍可使用 `./run-wsl.ps1 studio`。

- 拖动节点、配置执行依赖和候选代码继承；可增加同一职责的多个提案 agent。
- 编辑每个 agent 的 prompt、工作区别名、可见上下文和源文件。
- 模型重构可加载 LLM4MIP 原生 Skill 的 SCIP 适配版；SCIP 调优默认使用 [LDST 日志驱动语义调优](docs/ldst.md)，根据求解日志迭代稀疏参数修改；旧 MILP-Evo 模式保留以复现实验。
- 点击“分别选模型”逐节点分配网关模型，或点击“统一选模型”应用到整个团队。
- 预览实际发送的项目 prompt 和上下文，保存、导入或导出团队配置。
- 启动 Demo 或真实 Claude 实验，查看日志、候选评测、每次 agent 调用和生产包路径。

这些设置实际驱动执行器。每次运行冻结团队快照，之后编辑草稿不影响正在运行的实验。详见 [Studio 使用说明](docs/studio.md)。

初始业务模型已接入 **TECCL AllGather SCIP**，详见 [AllGather 模型与实例说明](docs/teccl-allgather.md)。本机网关凭据使用 Windows DPAPI 加密存放，启动方式见 [本地网关启动器](docs/local-gateway.md)。

## 分工与执行方式

| Agent | 责任 | 可提交的修改 |
|---|---|---|
| diagnostic | 阅读模型、训练实例与真实 SCIP 结果，定位优化方向 | 诊断报告 |
| formulation | 等价重构、界收紧、有效不等式 | model.py、mapping.py |
| tuning | LDST 日志驱动语义调优（默认） | 经白名单、稀疏编辑、去重和训练评测选出的 settings.json |
| heuristic | 初始解、修复、邻域等专用实现 | solver.py |
| verifier | 独立检查参数适用条件、解映射和退化风险 | 接受/拒绝建议 |
| reporter | 汇总实验与局限 | 报告 |

Python controller 负责调度、超时、候选隔离、调用真实 SCIP、判定门槛和导出。每个 agent 是独立 Claude Code 进程/上下文；同一依赖层的候选 agent 可并行提案，SCIP benchmark 串行运行。各角色通过结构化 JSON 提交完整文件，controller 只接受角色允许修改的文件。

这不是在一个 prompt 中模拟多人聊天，也不依赖实验性原生 Agent Teams。Claude Code 提供推理、上下文和工具执行内核；多 agent 生命周期与实验控制在 Python 中。

## 当前机器上运行

项目目录：`D:\teccl\claude-milp-lab`。当前测试使用 WSL Ubuntu-22.04 的独立 `.venv-linux`；原 Windows 环境的 SCIP DLL 无法载入，因此没有修改它。

在 WSL 终端中：

```bash
cd /mnt/d/teccl/claude-milp-lab
.venv-linux/bin/python -m milp_lab doctor
.venv-linux/bin/python -m unittest discover -s tests -v
.venv-linux/bin/python -m milp_lab demo
```

也可在此目录的 PowerShell 中执行 `./run-wsl.ps1 doctor` 或 `./run-wsl.ps1 demo`。真实 gateway 的环境变量应在运行 agent 的 WSL shell 内设置。

本机项目 `.tools/claude` 已下载官方原生 Linux CLI 并核对发布 SHA-256，后端可自动发现。它不改变全局安装。本机网关已配置，默认 `kimi-k2.7-code` 已通过实际 Claude Code 结构化调用检查。

`demo` 不需要 API key：用固定提案模拟 agent 的输出，但 **模型求解、原模型解检查、性能对比和生产包导出都实际执行**。它不是 LLM 效果实验，微小示例也不能用来证明性能收益。

新机器可用 Python 3.10+ 安装：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

## 接入你的 OpenAI 兼容 gateway

Claude Code 需要支持的协议，不能简单把 OpenAI `/v1` 地址填进 `ANTHROPIC_BASE_URL`。本项目提供无需额外依赖的本地桥接器，并保留可选 LiteLLM 配置：

```text
Claude Code agents -> Anthropic Messages -> localhost bridge -> OpenAI chat completions gateway
```

按 [gateway 接入文档](docs/gateway.md) 设置模型名、base URL 和环境变量。key 只在你本地设置，不用发进聊天、提交 Git 或写进模型文件。`.env.example` 是示例，本项目不会自动加载 `.env`。

实际调用：

```bash
python -m milp_lab optimize --project examples/facility --config config.example.json
```

模型需要支持工具调用和足够的上下文。内置桥接仅实现本项目所需的文本/工具协议子集，不是通用 Anthropic 代理；它先完整接收上游响应，再输出 Claude Code 需要的 SSE 事件。真实模型质量、网关兼容性和收费仍需实际接入后测量。Claude Code 官方不支持对非 Claude 上游模型的兼容性承诺。

## 接入你的 MILP

一个模型项目包含：

```text
my_model/
  model.py          # build_model(params) -> pyscipopt.Model
  domain.json       # 原始业务输入 JSON Schema，不允许 agent 改动
  instances.json    # train / validation / test，各自 id + params
  mapping.py        # 可选：候选解映射回原变量名
  solver.py         # 可选：configure(model, params)
  settings.json     # 可选：SCIP 算法参数
```

完整接口和样例见 [模型契约](docs/model-contract.md)。第一版要求这些文件自包含，不自动迁移其他项目的包、数据文件或依赖。模型目标方向与目标值必须保持不变；任意目标缩放、非线性模型和外部求解服务不在本版范围内。

## 实验门槛

1. 快照原始模型，校验参数 schema、实例 ID 和数据分割，记录配置及来源哈希。
2. 同等时间、gap、随机种子和线程设置下测量原始模型。
3. 分别生成模型、配置、启发式候选；不让提案改 evaluator 或原始 domain。
4. 每个有解候选映射回原模型，检查变量完整性、数值、可行性及目标一致性。
5. 与参考最优值比较；错误不可行声明、退化解、未达到原有 gap 目标都会被拒绝。
6. 训练集筛选、独立 agent 审查、验证集选优。冻结最终候选后才运行测试集。
7. 测试不过则导出原始方案；通过则导出候选。每次重开搜索必须避免反复利用同一测试集。

性能指标为成对、带 0.1 秒平移的几何平均耗时比，包含子进程启动、建模、求解、原解恢复与校验以及结果读取。设定 `gap_limit=0` 时，候选必须在每个可行样本上返回 SCIP 的 `optimal` 状态并通过原模型校验。仅基线和候选都证明最优的实例与种子对进入耗时比；基线未证最优的行保留原始记录，不用超时罚分推算加速。双方均证明不可行的行只做正确性检查。没有可比的证明耗时则不报告实测改善。正 gap 模式沿用未达标的 10 倍时限罚分。默认要求至少 1.05x 改善，单实例最多 2x 变慢。

## 产物和生产调用

```text
runs/<timestamp-id>/
  reference/        # 原模型快照
  candidates/       # 独立候选
  workspaces/       # 按节点别名组织的 prompt、上下文与结构化答复
  measurements/     # 逐实例、逐种子的 SCIP 实测
  history.json      # 选择与淘汰依据
  events.jsonl      # 执行记录
  release.json      # 最终选择和验证级别
  report.md
  bundle/           # 独立生产求解包
```

生产包的 `solve.py` 提供 `solve(params, time_limit=30)`，也可以执行：

```bash
python runs/<run-id>/bundle/solve.py --params examples/facility/params.json --output solution.json
```

生产只依赖 PySCIPOpt 和 jsonschema，不需要 Claude、LiteLLM 或 API key。其运行时仍会检查输入参数并把输出解放回原模型验证。

## 当前边界

- Agent 不直接执行 shell 或改 evaluator；代码提案由本地 runner 在子进程中执行。**子进程隔离和超时不是安全沙箱**。本版面向你信任的模型/代码；处理陌生第三方代码需要容器、网络禁用和系统级资源限制后再部署。
- 原始业务参数和源码会作为上下文发到你配置的模型 gateway；测试集不会进入提案上下文。运行目录含业务数据，应按你的数据策略管理。
- 自动审查不是形式化证明。尚未接入 Lean/FLARE 或可检查的变换证明库。
- 第一版调优是 agent 提案搜索，尚未接入 SMAC；没有声称实现通用自动 Benders/列生成或神经分支训练。
- 有持久化实验产物；当前不支持中断续跑。没有自动生产部署。
- `max_budget_usd` 是 Claude Code 的客户端估算上限，可能不反映自定义模型/网关的真实价格；真实硬预算应在 gateway 配置。轮数、每次调用最大轮次和超时也有限制。

参考：[Claude Code 编程调用](https://code.claude.com/docs/en/headless)、[CLI](https://code.claude.com/docs/en/cli-reference)、[网关协议](https://code.claude.com/docs/en/llm-gateway)、[PySCIPOpt](https://pyscipopt.readthedocs.io/en/stable/)。
