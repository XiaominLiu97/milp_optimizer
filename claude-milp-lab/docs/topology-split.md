# 按拓扑划分的 AllGather 数据集

当前默认项目是 `examples/teccl_topology_split_v1`，默认团队是 `teams/topology-optimization.json`。控制台和 `run-exact-team.ps1` 都读取 `teams/exact-active.json`，避免页面展示的配置与实际运行不同。

| 集合 | 唯一拓扑类型 | 固定拓扑规模 | 实例 |
|---|---|---|---|
| train | Mesh | 3×3、单机箱 | 时隙 6 / 8 / 10，各 1 个 |
| validation | DGX1 | 单机箱 | 时隙 6 / 8 / 10，各 1 个 |
| test | DGX2 | 双机箱 | 时隙 6 / 8 / 10，各 1 个 |

三个集合都使用 AllGather、PAPER 目标、单 chunk、chunk_size=0.0625、ONE_SHOT、SLOWEST_LINK epoch、switch_copy=true。相同时隙数出现在不同集合不会引入拓扑重叠；分组键为 TopologyParams.name，比只按完整参数或机箱数量分组更严格。同一种拓扑改时隙、chunk 或机箱数仍不能跨集合。

`split_protocol.json` 冻结分组、数量和整个 instances.json 的规范化 SHA256。执行器在运行前检查 schema、实例去重、拓扑交集、声明一致性和哈希；任一失败均拒绝启动。新增实验若需要修改数据，应另建版本。带此协议的项目禁止使用历史 seed_candidate。

提案、参数调优、映射修复和独立审查只收到 train 实例和训练测量。多轮 history 中的 validation/test 指标及 champion_validation_speedup 被移除。验证仍由控制器用于选择候选，因此所选候选本身是间接验证反馈；验证集不是最终测试集。测试在所有优化轮次结束、候选冻结后执行，失败只能回退，不允许再用该测试结果优化。最终 reporter 可读取结果和划分说明。

新团队使用 `docs/topology-agent-methodology.md` 中的通用方法，不附带旧拓扑的具体成绩或旧候选实现。但完整模型源码仍包含各拓扑构造函数，而且项目历史曾研究过这些类型。因此准确表述是“本次优化实例与测量按拓扑隔离”，不是“模型从未见过这些拓扑”或“已证明任意新拓扑泛化”。这里只配置了一个方向，不能替代覆盖更多拓扑和重复种子的实验。

旧的 v1/v2/v3 数据集及三次真实运行保持原样。控制台上方显示下一次运行的拓扑划分；每条历史记录另显示其原始划分，旧的 Mesh+NDv2 实验不会被重标为拓扑留出。

运行：

```powershell
cd D:\teccl\claude-milp-lab
.\run-exact-team.ps1       # 新拓扑划分，1 轮 / seed 0 / 每 MILP 30s / Gap=0
.\run-exact-team.ps1 -Full # 同一冻结划分，2 轮 / seeds 0,1,2
```

也可在 <http://127.0.0.1:8780/> 点击“运行新实验”。`runs/topology-dataset-check/checks.json` 是早期建模检查，不是优化结果；真实运行以各目录的 release.json 为准。

流程恢复：MILP 映射最多修复三次，逐次读取最新训练错误，重复内容立即停止。只允许修改 mapping.py。通过训练校验后先做独立审查，再供下游继承；参数与 backend 遇到上游失败均回退到本轮开始时的已验证 champion，并分别运行。每次试验和回退在事件时间线保留。API 调用成功不代表候选正确或性能达标。

2026-12-09 首次拓扑隔离实验 `20261209T081132Z-70add8a5` 因映射失败保留基线。后续流程修复仅依据训练错误；同一数据集的再次运行属于重复实验，不能称为新的、从未观察过的最终测试。
