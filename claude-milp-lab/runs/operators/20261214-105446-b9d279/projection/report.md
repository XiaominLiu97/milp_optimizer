# 流变量投影 · 独立复评

冻结组合 `arrival`，未达门槛。共 132 行，最优 132，不可行 0，限时 0，启发式接受 38 个解。

只覆盖无交换机的 PAPER 目标。投影去掉可由到达事件精确恢复的变量，并在建模阶段固定过早流，加入同一链路的前缀不等式。arrival.heur 在上述模型上增加 Agent 生成的调度启发式。两组都与 v2 配对，按完整同质量证明的场景对耗时中位数之比取几何平均。DGX1 仅对本轮的 Mesh 训练留出，第一轮已见。

| 集合 | 组合 | 完整 / 总数 | 速度比 |
|---|---|---:|---:|
| train | arrival | 8/8 | 0.825× |
| train | arrival.heur | 8/8 | 0.811× |
| validation | arrival | 4/4 | 0.602× |
| validation | arrival.heur | 4/4 | 0.612× |
| configuration_test | arrival | 6/6 | 0.675× |
| configuration_test | arrival.heur | 6/6 | 0.717× |
| topology_test | arrival | 4/4 | 0.730× |
| topology_test | arrival.heur | 4/4 | 0.724× |

## 所有集合按组累计

| 组别 | 计次 | 变量 | 约束 | LP 迭代 | SCIP 秒 | 端到端秒 |
|---|---:|---:|---:|---:|---:|---:|
| v2 | 44 | 177972 | 215240 | 5491 | 5.598 | 14.289 |
| arrival | 44 | 80460 | 74968 | 5393 | 14.068 | 22.167 |
| arrival.heur | 44 | 80460 | 74968 | 4322 | 13.724 | 22.019 |

| 样例 | 组合 | v2 秒 | 投影秒 | 速度比 | 状态 |
|---|---|---:|---:|---:|---|
| Mesh-train-0 | arrival | 0.157 | 0.321 | 0.488× | optimal, optimal |
| Mesh-train-1 | arrival | 0.279 | 0.667 | 0.418× | optimal, optimal |
| Mesh-train-2 | arrival | 0.297 | 0.383 | 0.774× | optimal, optimal |
| Mesh-train-3 | arrival | 0.333 | 0.210 | 1.586× | optimal, optimal |
| Mesh-train-4 | arrival | 0.182 | 0.172 | 1.060× | optimal, optimal |
| Mesh-train-5 | arrival | 0.225 | 0.206 | 1.090× | optimal, optimal |
| Mesh-train-6 | arrival | 0.501 | 0.457 | 1.098× | optimal, optimal |
| Mesh-train-7 | arrival | 0.598 | 0.886 | 0.675× | optimal, optimal |
| Mesh-train-0 | arrival.heur | 0.157 | 0.212 | 0.740× | optimal, optimal |
| Mesh-train-1 | arrival.heur | 0.279 | 0.648 | 0.431× | optimal, optimal |
| Mesh-train-2 | arrival.heur | 0.297 | 0.369 | 0.804× | optimal, optimal |
| Mesh-train-3 | arrival.heur | 0.333 | 0.223 | 1.497× | optimal, optimal |
| Mesh-train-4 | arrival.heur | 0.182 | 0.167 | 1.093× | optimal, optimal |
| Mesh-train-5 | arrival.heur | 0.225 | 0.323 | 0.695× | optimal, optimal |
| Mesh-train-6 | arrival.heur | 0.501 | 0.490 | 1.022× | optimal, optimal |
| Mesh-train-7 | arrival.heur | 0.598 | 0.957 | 0.626× | optimal, optimal |
| Mesh-validation-0 | arrival | 0.154 | 0.380 | 0.406× | optimal, optimal |
| Mesh-validation-1 | arrival | 0.276 | 0.564 | 0.489× | optimal, optimal |
| Mesh-validation-2 | arrival | 0.250 | 0.272 | 0.917× | optimal, optimal |
| Mesh-validation-3 | arrival | 0.584 | 0.806 | 0.724× | optimal, optimal |
| Mesh-validation-0 | arrival.heur | 0.154 | 0.349 | 0.442× | optimal, optimal |
| Mesh-validation-1 | arrival.heur | 0.276 | 0.617 | 0.447× | optimal, optimal |
| Mesh-validation-2 | arrival.heur | 0.250 | 0.257 | 0.970× | optimal, optimal |
| Mesh-validation-3 | arrival.heur | 0.584 | 0.800 | 0.730× | optimal, optimal |
| Mesh-configuration_test-0 | arrival | 0.090 | 0.089 | 1.009× | optimal, optimal |
| Mesh-configuration_test-1 | arrival | 0.137 | 0.250 | 0.547× | optimal, optimal |
| Mesh-configuration_test-2 | arrival | 0.270 | 1.323 | 0.204× | optimal, optimal |
| Mesh-configuration_test-3 | arrival | 0.392 | 0.431 | 0.910× | optimal, optimal |
| Mesh-configuration_test-4 | arrival | 0.213 | 0.212 | 1.006× | optimal, optimal |
| Mesh-configuration_test-5 | arrival | 0.511 | 0.557 | 0.917× | optimal, optimal |
| Mesh-configuration_test-0 | arrival.heur | 0.090 | 0.104 | 0.863× | optimal, optimal |
| Mesh-configuration_test-1 | arrival.heur | 0.137 | 0.224 | 0.609× | optimal, optimal |
| Mesh-configuration_test-2 | arrival.heur | 0.270 | 1.159 | 0.233× | optimal, optimal |
| Mesh-configuration_test-3 | arrival.heur | 0.392 | 0.292 | 1.344× | optimal, optimal |
| Mesh-configuration_test-4 | arrival.heur | 0.213 | 0.216 | 0.988× | optimal, optimal |
| Mesh-configuration_test-5 | arrival.heur | 0.511 | 0.610 | 0.839× | optimal, optimal |
| DGX1-topology_test-0 | arrival | 0.256 | 0.241 | 1.060× | optimal, optimal |
| DGX1-topology_test-1 | arrival | 0.491 | 0.762 | 0.644× | optimal, optimal |
| DGX1-topology_test-2 | arrival | 0.734 | 1.664 | 0.441× | optimal, optimal |
| DGX1-topology_test-3 | arrival | 0.216 | 0.230 | 0.941× | optimal, optimal |
| DGX1-topology_test-0 | arrival.heur | 0.256 | 0.258 | 0.991× | optimal, optimal |
| DGX1-topology_test-1 | arrival.heur | 0.491 | 0.758 | 0.648× | optimal, optimal |
| DGX1-topology_test-2 | arrival.heur | 0.734 | 1.769 | 0.415× | optimal, optimal |
| DGX1-topology_test-3 | arrival.heur | 0.216 | 0.209 | 1.033× | optimal, optimal |
