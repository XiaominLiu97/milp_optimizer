# 离线优化后，在新拓扑和新配置上求解

交付物是参数化的精确 MILP 和冻结求解策略，而不是某个固定实例的答案。新输入直接进入本地求解器，不需要 API key，也不需要重新运行 agent team。当前入口由 `teams/transfer-active.json` 指向不可变包。

## 使用

在 `D:\teccl\claude-milp-lab` 的 PowerShell 中运行：

```powershell
./run-transfer-solver.ps1 -InputFile examples/transfer-scenarios/mesh-more-latency.json -OutputFile results/new-scenario.json
```

如果希望逐步积累生产场景的可行调度供以后使用：

```powershell
./run-transfer-solver.ps1 -InputFile examples/transfer-scenarios/ndv2-source.json -OutputFile results/ndv2-source.json -CachePath .local/production-schedules.json
./run-transfer-solver.ps1 -InputFile examples/transfer-scenarios/ndv2-new-config.json -OutputFile results/ndv2-new-config.json -CachePath .local/production-schedules.json
```

也可在已安装包内 `requirements.txt` 依赖的 Python 环境运行 `accelerator/solve.py --input INPUT.json --output OUTPUT.json`。重复调用的应用可导入导出包的 `solve.Accelerator`，建立一次实例后串行调用 `solve()`；返回 `(result, optional_bank_entry)`。

## 能改变的输入

保留现有四类拓扑构造：Mesh 的 `side_length=2..4`，DGX1 单机箱，DGX2 原构造固定双机箱，NDv2 的 `chassis=1..4`。`chunk_size` 单位为 GB。现有 collective、目标函数、时隙和 switch-copy 参数继续生效。只支持 AllGather 的显式时隙数 `num_epochs=2..128`，目前没有把外层自动最小时隙搜索接入这个入口。

新增 `TopologyParams` 字段：

| 字段 | 含义 |
| --- | --- |
| `bandwidth_scale` | 所有现有有向链路的带宽倍率，必须大于 0 |
| `latency_scale` | 所有现有有向链路的时延倍率，非负 |
| `latency_us` | 用指定微秒数覆盖所有现有链路时延 |
| `link_overrides` | 指定 `src`、`dst` 的单条有向链路覆盖，可包含 `bandwidth_GBps`、`latency_us` |

覆盖顺序：原拓扑构造 → 全局倍率 → 全局绝对时延 → 单链路绝对覆盖 → 重新计算时隙及延迟索引。单链路带宽单位是 **GB/s**，不是 Gb/s；不会凭空增加不存在的边。节点编号取自原拓扑构造。

这些字段直接改变真实建模参数，包括原来在 NDv2/DGX2 构造函数里写死的值。结果中的 `effective_topology` 返回实际 capacity、alpha、交换机集合和时隙时长，可以核对输入是否生效。

TECCL 使用离散时隙和 `alpha_threshold`；小于量化阈值的 latency 变化可能不改变整数时延。`switch_to_gpu_link_on=false` 还保留原模型的交换机瞬时发送语义；需要该链路实际传输时间时，应明确选择对应开关。显式 `epoch_duration` 固定时隙长度；自动最快/最慢链路时隙会随带宽变化重新计算。

## 在线执行流程

1. 检查冻结包指纹、输入范围，按新场景生成优化后的完整 MILP。
2. 从结构与容量/时延特征选择离线通过验收的 SCIP 参数；超出训练覆盖范围使用默认参数。本次没有参数方案通过独立验证，所以保留默认。
3. 自动模式仅对来源求解较慢的可行调度尝试复用，避免校验开销超过收益。门槛取训练准备耗时中位数的 5 倍且不少于 0.25 秒，是保守的成本规则，不是热启动一定提速的保证。
4. 当前实现按相同节点身份、节点/交换机集合、chunks、时隙数和目标类型寻找候选。完整变量集合及新场景原模型约束均通过后，才提交给 SCIP。换规模、换路由或时延导致不兼容时拒绝该调度，不猜测节点映射或自动改路。
5. 无论有没有初始解，都继续完整 gap=0 搜索；最终解再次恢复到新场景原模型验证。旧实例最优性不会被当成新实例最优性。

`-WarmStart always` 可强制尝试兼容性检查，用于诊断；`off` 禁用调度复用。默认 `auto` 避免在小实例上支付无收益的启动校验成本。生产缓存位于包外，带包版本标识；它不改写离线策略和冻结训练库。

**跨拓扑类型主要复用精确 formulation；热启动仅复用经过新模型验证的兼容调度。** 当前不包含跨不同节点规模的路径重映射，也没有把 MILP 替换成启发式。

## 离线与评测边界

`tools/benchmark_transfer_accelerator.py` 使用 Mesh/DGX1 训练，NDv2 选择参数，冻结后在 DGX2 测试；另设同族带宽、latency、单链路和规模变化测试。这两种测试分开报告。测试阶段只读训练调度库，不用测试答案回流训练。历史开发已见过这些拓扑源码，不能把本轮分组称为开发过程完全盲测。

对照分原 formulation、优化 formulation 冷启动、冻结加速策略、强制复用诊断。计时包含工作进程内建模、查找/校验初始解、求解和最终校验，不包含解释器启动；离线训练和包加载另计。

新的场景可能退化或不可行。超时不会被解释为不可行；新时延导致的不可行会保留 SCIP 的证明状态。加速比只比较相同质量结果，有限测试不代表所有参数都更快。
