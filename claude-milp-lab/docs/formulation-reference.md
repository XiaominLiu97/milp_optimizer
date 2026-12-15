# Formulation agent 的研究参考与使用边界

本项目把 LLM4MIP 中适合生产 MILP 改写的思路整理为可编辑参考资料。它提供候选方向，不替代参数域上的正确性证明，也不代表这些方向已在 TECCL 上产生加速。

## 已知拓扑上的离线优化

设计时已知目标拓扑，线上调用冻结的 `build_model(params)`、SCIP 和解映射。块大小与块数是独立的输入。每轮把当前父模型的 `measurements` 与原模型的 `reference_measurements` 按实例和种子配对。若上一轮候选没有被选中，可从该节点历史的 `training_observations` 查看它实际慢在建模、求解还是映射校验。这些数据只来自训练集，并受节点上下文开关控制。

当 `gap_limit=0` 时，以新进程启动至通过原模型校验并读回结果的耗时衡量改善。候选达到时限但已有可行解，仍未达标。候选能证明最优而基线超时时，记录证明成功和耗时，该对没有可直接测量的加速倍数。NDv2 的训练集同时有自动和固定 epoch 时长的样本，以区分参数缩放和实际模型变化。

本地可用 `python tools/check_formulation_proofs.py runs/my-training.json` 检查固定的 NDv2 种子候选。脚本读取 Studio 的时间预算和种子，交替运行原模型与候选，保存每次的状态、目标值、阶段耗时和总耗时。默认只使用训练集。固定候选后可用 `--split validation` 复测；最终测试应在验证通过后进行。该脚本不调用模型网关。

验收结果中，`speedup` 只描述直接可比的运行，`timed_pairs` 是分母中的样本对数。如果原模型达到了 SCIP 时间上限，但候选已证最优，`selection_score` 以原模型实际 SCIP 求解时长和配置时限的较小值作为保守参照，并用候选完整的进程耗时比较。此类样本计入 `censored_pairs`，允许离线筛选继续，不产生虚构的原模型最优时间。没有任何成对最优的运行时，`speedup` 为空。

## 原生 Claude Code Skill

现在同时提供原生插件 `llm4mip-formulation`，入口为 `/llm4mip-formulation:mip-formulation`。这是官方 dual skill 的 **SCIP 模型重构适配版**：完整保留官方 `SKILL.md` 原文以及 `dual-playbook.md`、`bound-validity.md`、`recent-dual-mechanisms.md` 三份原文资料，使用独立入口约束生产模型的等价性、原变量恢复及结构化输出。没有安装 primal skill，也不自动运行官方的外部检索、COPT/Gurobi 求解脚本或下界研究流程。下载来源、保留范围与 SHA-256 记录在包内 `SOURCES.json` 和 `manifest.json`。

前端「模型重构」节点中的「LLM4MIP 模型重构 Skill」开关控制节点 `skills`。它独立于可编辑的「方法参考」和 `reference_material` 开关。默认新团队启用；旧团队缺少该字段时保持关闭，本次安装显式为当前团队的模型重构节点开启。保存后的配置只影响新实验，已开始的实验继续使用其快照。

执行器为每次启用 Skill 的调用校验并复制固定包，通过 `--plugin-dir` 和首行原生命令显式加载，继续使用 `--bare` 跳过环境中的其他配置。仅提供 `Skill` 和 `Read` 工具，配合 `--restricted` 将读取限制在该次调用工作区；不开放 shell、文件修改、网络或 MCP 工具。模型源码仍由所选上下文提供，验证集和测试集不放入这个工作区。需要支持这些参数的 Claude Code 版本；不支持时调用失败，不自动降级为更宽权限。

每次调用目录保存实际 Skill 副本、`skill_manifest.json` 及 `call_status.json` 中的插件版本、原生命令和清单哈希。Studio「Agent 调用 → 调用状态」可查看这些记录。原生 Skill 的正文由 Claude Code 展开，不属于前端的「完整项目 Prompt」文本；前端上下文预览会显示选中的 Skill 名称。

安装成功只证明资料和加载路径可用。候选是否正确、是否加速仍由独立审查和 SCIP 实测决定；本次安装不等于重新运行已完成的实验。

## 小修改与传输大小

模型重构可返回完整 `{path, content}`，或精确片段修改 `{path, base_sha256, edits: [{old, new}]}`。后者应从实际上下文的 `source_sha256[path]` 复制指纹；每段非空原文必须在父文件中唯一出现，所有匹配区间不得重叠。执行器校验指纹、角色和文件边界，物化完整文件并检查 Python 语法后，再走同样的 SCIP、映射、独立审查和验收流程。其他 agent 仍使用完整文件格式。片段修改不会免除消元变量的 `mapping.py` 恢复义务。

发送到 Claude Code 前，仅对完全相同的当前/原始源码及重复诊断使用带指纹的上下文内引用；不同源码保留完整内容，未选择的源码不会被补入。`context.json` 保留展开后的原始上下文，`transmitted_context.json` 保存实际发送的数据，`call_status.json` 记录前后字节数和引用数。Studio 的「发送的上下文」优先显示后者。这些变化减少重复输入和整文件输出负担，不保证上游模型在任意大小任务中都不超时。

## 来源与精确范围

主要来源是 Huang、Gao、Ge、Udell、Ye 的 [How Much Can Large Language Models Help Solve MIPs?](https://llm4mip.github.io/technical-report.pdf)，本次读取的版本日期为 **2026-11-27**，共 19 页；以下使用 PDF 印刷页码。

下载文件 SHA-256：`95ad3cb1c6fc2a754469558f146ae9b4ac461d459147f9d71440341621f72d7c`，与用户链接中的版本前缀 `95ad3cb1` 一致。

| 原文位置 | 本项目采用的内容 |
|---|---|
| [§3.1，第 6 页，Table 2 与方法解释](https://llm4mip.github.io/technical-report.pdf#page=6) | 紧凑改写/分解、保持最优值的改写、对全部原可行解有效的不等式，是不同的方法类别；仅产生界的松弛不能自动视作原模型替代品。 |
| [§2.3，第 4 页](https://llm4mip.github.io/technical-report.pdf#page=4) | 一个可行向量容易逐约束核验，但双界及改写论证的验证更困难，需额外证据。 |
| [§2.4，第 4–5 页](https://llm4mip.github.io/technical-report.pdf#page=4) | 验证后记录可复用结构和失败尝试，逐步更新后续使用的技能。 |

更具体的 Big-M、on/off 凸包、精确聚合等机制来自作者的[官方 dual skill](https://llm4mip.github.io/skill/)，并非这份 PDF 中提供的 TECCL 专用公式。本地参考目录是 `D:/teccl/llm4mip-skill-reference/mip-dual-improve/references/`：

- `dual-playbook.md` 的 Route selection 与 Solver use and measurement：依据实际结构选择精确消元、聚合、界收紧或有效约束；更小的模型并不必然更快。
- `recent-dual-mechanisms.md` §2–3：有界状态分解、on/off 网络关系及物理界，要求原整数解可以构造相应的等成本表示。
- `bound-validity.md` 的 Reduction contract：单向映射足以支持某些下界，但要替代原模型，还需要正确的解恢复与最优值关系。

这些材料是参考内容。项目不继承其中其他求解器的优先级、长时间研究预算、外部工具权限或自动 API 调用；用户选择的 SCIP 与既有执行边界继续生效。

## 在 Agent Team Studio 中的行为

每个节点的 `reference` 是可编辑文本，最多 20,000 字符。默认只有 formulation 节点填入研究参考。勾选上下文 `reference_material` 才会发送该文本；取消后，调用上下文和预览都不包含它。完整资料保存在团队 JSON 中，实际运行的 `context.json` 保存该次真正发送的内容。空参考不从外部文件、URL 或旧上下文自动补全。

新建团队的 formulation prompt 提醒 agent 使用参考材料选择假设、读取当前轮次与历史、说明映射及证明义务。`loop_state` 也受上下文开关控制；预览中的轮次信息明确标为示例，实际调用使用执行器记录。兼容旧团队时仅补齐空 `reference` 字段，不覆写用户 prompt、模型或原有可见性选择。部署时若需给现有团队加载默认材料，应由明确的迁移步骤完成。

安全的“本轮没有改动”应输出 `approve=true, files=[]`，解释未发现有充分依据的改进。不能因为没有想到加速方法就否决后续调优；`approve=false` 用于候选变换不成立或缺少必要正确性依据。文件权限仍只有 `model.py` 与 `mapping.py`。

## TECCL 的条件化候选与证明义务

本节是结合本项目源码的工程建议，**不是论文已证明的结论，也不是已经执行的模型修改**。先核对当前基底中的变量、行、参数分支及 objective，再选择小而完整的改动。若假设只覆盖部分合法参数，应在模型内部验证条件并回退原构造，不能缩小输入参数域。

| 候选方向 | 需要证明并恢复的内容 |
|---|---|
| GPU 出边的 `max(outflow) <= buffer` 改为逐边 `flow <= buffer` | 对实际非空出边集合，两者在原变量上的投影一致；max 辅助量必须没有其他影响。恢复辅助量为该集合的 max，必要时恢复全部原 selector。不要顺带改写 switch 的等式分支。 |
| 中间 epoch 的需求满足变量代换为下一 epoch 的 buffer | 逐一使用原 `destination_constraints` 中的等式。最后 epoch 使用到达流和延迟的独立表达式，不能套用中间 epoch 代换。映射要恢复每个被删除的 `total_demand_*`，并保持目标项次数及系数。 |
| 固定源 buffer、switch buffer 和其他由等式唯一决定的量 | 先列出各参数分支的等式证明、索引范围和原 bounds。恢复每个原变量名；不要把无需求、无物理边等看似空白项误认成普遍固定量。 |
| Objective 1 的 summed-flow 激活界收紧或分解 | 该分支已有二元 `epoch_used` 与非负流。逐边蕴含来自原激活行；任何更小的 M 必须从该参数实例的原容量/时序/域推出，而非来自训练解。保留原单调关系及最小化 used epochs 的目标。 |
| Objective 2 的 all-demands-met 布尔关系 | 当每个参与的需求量都严格为 0/1 时，核对 `max(sum(demand)-(N-1),0)` 的语义，可研究 AND 线性化。必须保留 N 的实际索引集合、原辅助量和 selector 的解映射，以及 `-100` 目标系数。 |
| 时间窗、容量 cover、cutset 或冲突约束 | 从原模型证明对每个整数可行点成立。TECCL 允许复制并有 switch 即时传输及多 epoch 占用，不能照搬普通单商品守恒/路径 cut；证明不足时不添加。 |
| 对称消除或精确聚合 | 检查目标、容量、延迟、源/目的标签和每条旁侧约束。证明每个相关轨道存在保留的最优代表，并给出解恢复；“相同 chunk 名称”或“同容量节点”本身不足以建立对称性。 |

特别需要保留：四种拓扑的实际构造、NDv2 的 switch 标识、epoch 和 alpha/beta 索引、`switch_copy`、`switch_to_gpu_link_on`、`symmetry`、`use_one_less_epoch` 及三种原目标。PAPER 的目标仍是 `-100 * sum(demand rewards)`；添加正的流惩罚、改为 makespan、减少 horizon 或修正看似不自然的拓扑连接，都属于改变原任务。

尤其不要将 GPU 的 max 消元未经证明地套到 `switch_copy=True, symmetry=True`：该分支存在 `incoming == max(outgoing)` 等式，逐边上界会丢失等式的另一方向。原 `capacity_constraints` 对部分早期 `k < beta` 不添加容量行；补上直觉上合理的早期行也可能改变原可行集。Mesh 的实际连接与 NDv2 两机箱中的 switch 0/15 个需求端点应以供给的源代码为准。

候选应提供这些证据：原行与变量域、参数化前提、原解到候选的表示/最优代表覆盖、候选解到全部原变量的 lift、目标值恒等关系、预期影响的瓶颈和反例风险。对称消除可以删除非规范的等价解，但必须证明仍保留最优代表；不能删除所有最优解或只保留观察到的 incumbent 附近。

## 不接入 formulation 的操作

Lagrangian 松弛、仅下界投影、不完整列池、objective-cutoff 子问题、固定 incumbent 的邻域可以服务其他研究目的；没有完整等价和解恢复论证时，不得作为这里的生产模型。SCIP 调参、启发式回调及 warm start 分别由 tuning/heuristic agent 负责，不混入 formulation 文件以改变评测条件。

数值回填与对照实验提供经验验证；它们不能证明整个参数域的等价性。评测应同时覆盖构建、SCIP 求解、映射和原模型验证，沿用固定 time/gap/seed/tolerance 策略，并使用未参与选择的留出实例。参考材料和 prompt 本身的增加不产生任何已测得的加速结论。
