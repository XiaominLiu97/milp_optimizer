# 01 · TE-CCL 原始模型与精确求解

[项目首页](../../README.md) · [开发迭代记录](../../DEVELOPMENT.md#teccl) · [三种子计时表](ndv2.csv)

## 从哪一版开始

| 版本 | 用途 | 入口 |
| --- | --- | --- |
| 原始 TE-CCL | 追溯 Gurobi 建模、拓扑和样例 | [本地导入快照 778e5b2](https://github.com/XiaominLiu97/milp_optimizer/tree/778e5b2557739263a6b11f251162501775c7d4df) · [微软上游版本](https://github.com/microsoft/TE-CCL/tree/c128bf241e5b8bf6ce816b2fe5b8000baacb7c44) |
| 原始约束的 SCIP 版 | 适配器和差分试验的参照 | [冻结模型](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/tmp/exact_perf_baseline/teccl/solvers/allgather.py) · [SCIP 后端](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/tmp/exact_perf_baseline/teccl/scip_backend.py) |
| 精简 SCIP 版 | 运行原迭代流程、验证投影消元和热启动 | [AllGather](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/teccl/solvers/allgather.py) · [调度器](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/teccl/scheduler.py) · [运行方法](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/README_SCIP.md) |

## 结果与证据

**双机箱 NDv2 的调度质量保持一致。** 节点 0 是交换机，15 个需求端点产生 210 项非本地接收需求。每时隙 5 ms，10 个时隙完成，9 个时隙不可行。旧的 240 需求试验不进入比较。[输入](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/scip_inputs/ndv2_upstream_slow.json) · [需求与指标对照](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/results/ndv2_upstream_slow/comparison.json)

| 试验 | 观测 | 解释 |
| --- | --- | --- |
| 原迭代流程，种子 0、1、2 | SCIP 中位数 28.822 → 3.136 s，端到端 31.588 → 4.227 s | 两个中位数之比分别为 9.19× 和 7.47×。两组均为 SCIP 冷启动 |
| 固定 11 时隙，PAPER 目标 | 原版 120 s 超时，优化版 3.024 s 证明最优，目标 −177600 | 无法计算双方完成证明的精确耗时比 |
| 跨拓扑回归 | DGX1 为 0.0355 → 0.0142 s，DGX2 为 1.9847 → 2.4783 s | 目标值相同，DGX2 反而更慢 |
| 结构专用求解 | 2×2 Mesh 域内六组常驻进程几何平均 1520×，单次命令行样例 2.49× | 限特定时延、容量、块数和目标，使用可验证的构造解 |
| 原生 NDv2 重构 | 六个固定时域实例均证明最优，原版均限时 | 两个留出实例耗时 2.81 s 和 3.98 s |

[精确优化报告](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/results/exact_perf/REPORT.md) · [差分测试](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/test_exact_formulation.py) · [拓扑基准](https://github.com/XiaominLiu97/milp_optimizer/blob/f847460455e2651e9c1ab478d3f8dbccd7d596eb/results/topology_bench/comparison.html) · [Mesh 专用求解](../../claude-milp-lab/docs/teccl-mesh-production.md) · [NDv2 重构](../../claude-milp-lab/docs/teccl-native-ndv2.md) · [离线发布包](../../claude-milp-lab/releases/)

[ndv2.csv](ndv2.csv) 记录每个种子的 SCIP 和端到端秒数。文件名对应求解器分支的 `results/exact_perf/`。保留了种子 0 的实际文件名 `directmin0.json`。
