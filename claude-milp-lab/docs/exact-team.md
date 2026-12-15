# TECCL 精确优化团队

当前运行入口已切换到[按拓扑划分的数据集](topology-split.md)：Mesh 训练、DGX1 验证、DGX2 测试。下文 v1/v2/v3 和实测属于原来的同拓扑实例留出实验；它们保留用于审计，不会被重标为新划分结果。

这套团队将已验证的 MILP 变换和 SCIP 接口/调参经验整理为可执行流程。两个知识源分别是 [MILP 方法论](exact-milp-methodology.md) 和 [SCIP backend 方法论](exact-scip-methodology.md)。修改知识源后运行 `tools/build_exact_team.py`，会更新团队 JSON 和六个 `.claude/agents/` 定义，避免手工维护两份规则。

| Agent | 优化流程 | 产出 |
|---|---|---|
| diagnostic | 冻结语义→分解耗时→排列可检验假设→选择实验 | 诊断 JSON |
| milp_projection | 读分支→证明投影/提升→局部改写→完整解映射→读取测量反馈 | model.py / mapping.py |
| scip_parameters | 读 SCIP 日志→稀疏参数假设→真实试验→保留/撤销 | settings.json |
| scip_backend | 核对 API 阶段→核对 start 来源→可行性校验→加入解池→完整搜索→计入成本 | solver.py 或有依据的 no-change |
| verifier | 独立查双向等价→找反例→检查映射与原目标→检查测量可比性 | 接受/拒绝及修正要求 |
| reporter | 对齐已测数据→报告选择与退步→区分超时/最优→说明边界 | 结果报告 |

执行依赖：diagnostic → milp_projection → {scip_parameters, scip_backend} → verifier → reporter。两项 backend 提案继承 formulation 候选并单独评测；控制器不会未经验证自动合并它们。正式配置支持两轮反馈，首轮 live 配置用于有界端到端验收。SCIP 评测始终串行。

`mapping_repair_attempts=1` 启用每轮最多一次真实 agent 映射修复：仅在有解且原模型映射校验失败时触发，只允许修改 mapping.py，修复输入仅含训练证据；重新求解及原模型检查通过后才交给下游。文件边界由控制器强制执行，修复前后候选均保存。其他旧配置默认关闭此额外调用。

## 运行

```powershell
cd D:\teccl\claude-milp-lab
.\run-exact-team.ps1          # 一轮、种子 0、每 MILP 30 秒、Gap=0
.\run-exact-team.ps1 -Full    # 两轮、种子 0/1/2、无改善可提前停止
```

入口复用现有 DPAPI key。网关使用独立临时端口，不停止已有 Studio。每次 agent 调用最多 240 秒/4 turns；客户端 2 美元上限为 CLI 估计，不等于自定义网关硬计费上限。完整提示词、答复、调用状态与使用量写入各次运行目录；密钥不进入这些文件。

在 WSL 项目虚拟环境内：

```bash
.venv-linux/bin/python tools/build_exact_team.py
.venv-linux/bin/python tools/create_exact_team_project.py
.venv-linux/bin/python tools/preview_exact_team.py
.venv-linux/bin/python tools/install_exact_team_studio.py
.venv-linux/bin/python -m unittest tests.test_exact_team tests.test_launcher -q
```

`runs/exact-team-preview/` 是本地可审阅的发送内容预览，不进行 API 调用。候选 agent 只看训练输入；验证/测试实例用于控制器的独立选择与验收。输入家族以前已使用过，因此这是方法论驱动的复现实验，不是全新拓扑泛化证明。

CLI 是本次已验证的入口。已有 Studio 进程仍载入旧控制器；结束其正在运行的任务并重启后，再运行 install_exact_team_studio.py 才能载入新增映射修复配置。安装脚本会先检查版本，避免只更新一半设计；本次未停止已有 Studio 或其任务。

## 运行机制与真实性

沿用项目的 Python controller：每次角色调用启动独立真实 Claude Code CLI 进程/上下文，使用严格结构化输出。`.claude/agents/` 同时提供原生 subagent 定义，但此次可复现实验不依赖 Claude Code 的实验性原生 Agent Teams 调度器。团队显式选择现有网关允许的 qwen3.8-flash；网关默认 kimi-k2.7-code 保持不变。Claude Code 是执行内核，不表示上游模型是 Anthropic Claude。

首次 live 运行因模型错误地把 max 改成 sum，被训练差分和独立 verifier 拒绝；下游跳过，没有发布错误候选。修订流程加入合法复制反例、实际 binary 编码检查和索引恢复要求。重跑使用 `examples/teccl_exact_team_v2`，测试输入换为 Mesh h9 / NDv2 h13，保留训练集以验证针对训练错误的修正，不利用测试结果调参。

第二次 live 的 formulation 已正确求出 NDv2 最优值，但 mapping 错误使用不存在的时延元数据，仍被拒绝。第三次使用 `examples/teccl_exact_team_v3` 接续该真实 agent 提案，不手工修改其代码；`RECOVERY_PROVENANCE.json` 和 seed manifest 记录来源及已知失败，真实 formulation agent 执行 mapping-only 修复，然后执行完整下游流程。第三次新测试为 Mesh h10 / NDv2 h14。此路径是接续修复，不称为第三次从零独立发现。

`tools/replay_exact_method.py` 是单独的本地确定性方法回放，明确标注 NOT agent-generated；它不向 live 团队注入优化代码，也不能冒充 LLM 独立发现的结果。接续种子来自第二次真实 agent 提案，原样保留了失败映射。上一轮源项目 9.19× 中位数也不应当成新团队本轮成绩。

## 结果位置

- `runs/exact-team/<run-id>/`：真实团队实验、候选、测量、发布选择及生产 bundle。
- `runs/exact-method-local-replay/`：本地方法回放的源码哈希及真实 SCIP 对照。
- `runs/exact-team-preview/manifest.json`：待发送数据类别、来源哈希及排除项。

100 倍目标由实际配对数据判断。基线未证明最优的行单列，不能用超时罚值计算“证明最优提速”。保留无改善和退步结果；最终可合法保留 baseline。

## 本次完成结果

真实完整运行 `20261209T040922Z-6c8b1c5e` 已结束。训练 NDv2 h11 从原模型 30 秒未证最优，变为候选 2.806 秒证最优；测试 Mesh h10 的端到端配对指标为 1.638 倍，但 NDv2 h14 候选 30 秒仍有 2.87% Gap，因此最终发布门槛拒绝候选，bundle 保留 baseline。没有达到 100 倍，也不能把单个 Mesh 的指标当成整个测试集提速。

后续源码审查复现了真实修复中 NDv2 单机箱 no-copy 的映射名称错误，独立 verifier 曾漏报。`tools/audit_exact_team_candidate.py` 在独立目录修正该边界；17 组结构覆盖和 4 组数值差分通过。审查后候选是实验产物，不冒充通过新测试门槛的发布版本；原始 live 候选、答复、测量和发布决定保持原样。

详见 `runs/exact-team/20261209T040922Z-6c8b1c5e/RESULTS.zh-CN.md`。重复运行默认示例仅用于复现；后续优化若看过该测试结果，应另设冻结测试集。
