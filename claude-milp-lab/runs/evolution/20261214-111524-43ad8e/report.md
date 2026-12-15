# TE-CCL 算子自主迭代实验

冻结组合 `seed.joint`。未通过稳定性门槛，保留 v2。共 456 次正式测量，最优 432，不可行 18，限时 6，回调错误 0。

速度比为 v2 端到端时间除以候选时间，按同一输入所有种子配对完成的耗时中位数计算，再对场景取几何平均。bare 仅使用库存 MILP。训练挑选有效算子方案。验证与测试同时运行 v2、bare 和冻结组合。强制分支诊断不参与这些测量。

| 集合 | 方案 | 完整场景 | 胜过 v2 | 速度比 | 最差场景 | 逐种子几何平均 |
|---|---|---:|---:|---:|---:|---|
| 初代初筛 | bare | 4/4 | 3 | 1.239× | 0.993× | 1.239× |
| 初代初筛 | seed.prop | 4/4 | 4 | 1.259× | 1.113× | 1.259× |
| 初代初筛 | seed.sepa | 4/4 | 4 | 1.238× | 1.127× | 1.238× |
| 初代初筛 | seed.branch | 4/4 | 3 | 1.068× | 0.887× | 1.068× |
| 初代初筛 | seed.joint | 4/4 | 4 | 1.287× | 1.070× | 1.287× |
| 反馈后初筛 | bare | 4/4 | 4 | 1.381× | 1.087× | 1.381× |
| 反馈后初筛 | mutant.prop | 4/4 | 3 | 1.170× | 0.712× | 1.170× |
| 反馈后初筛 | mutant.sepa | 4/4 | 4 | 1.274× | 1.037× | 1.274× |
| 反馈后初筛 | mutant.branch | 4/4 | 4 | 1.290× | 1.190× | 1.290× |
| 反馈后初筛 | mutant.joint | 4/4 | 4 | 1.359× | 1.166× | 1.359× |
| 训练复评 | bare | 24/24 | 22 | 1.166× | 0.851× | 1.223×, 1.115× |
| 训练复评 | seed.joint | 24/24 | 19 | 1.054× | 0.712× | 1.085×, 1.018× |
| 训练复评 | mutant.joint | 24/24 | 14 | 1.028× | 0.608× | 1.050×, 1.012× |
| 验证 | bare | 6/6 | 6 | 1.269× | 1.124× | 1.232×, 1.350×, 1.246× |
| 验证 | seed.joint | 6/6 | 6 | 1.100× | 1.002× | 1.086×, 1.161×, 1.072× |
| 新配置测试 | bare | 14/15 | 13 | 1.152× | — | 1.144×, 1.229×, 1.109× |
| 新配置测试 | seed.joint | 14/15 | 12 | 1.137× | — | 1.106×, 1.168×, 1.047× |
| DGX2 留出测试 | bare | 3/3 | 3 | 2.041× | 1.174× | 2.372×, 1.733×, 2.193× |
| DGX2 留出测试 | seed.joint | 3/3 | 3 | 1.707× | 1.129× | 1.954×, 1.633×, 1.728× |

## 测试集按拓扑分组

| 拓扑 | 方案 | 完成 / 总数 | 胜出 | 速度比 |
|---|---|---:|---:|---:|
| Mesh | bare | 8/8 | 8 | 1.170× |
| Mesh | seed.joint | 8/8 | 7 | 1.129× |
| DGX1 | bare | 3/3 | 2 | 1.061× |
| DGX1 | seed.joint | 3/3 | 2 | 1.075× |
| NDv2 | bare | 3/4 | 3 | 1.200× |
| NDv2 | seed.joint | 3/4 | 3 | 1.229× |
| DGX2 | bare | 3/3 | 3 | 2.041× |
| DGX2 | seed.joint | 3/3 | 3 | 1.707× |

## 冻结组合按参数分组

不同维度可重复包含同一输入。β 取链路实际吞吐量的倒数，按每块微秒数表示。这些描述性分组不能证明单参数的因果效应。

| 分组 | 配对完成 | 相对 v2 | 相对纯 MILP |
|---|---:|---:|---:|
| 块数 2 | 4/4 | 1.003× | 0.926× |
| α ≥ 200 μs | 14/15 | 1.224× | 0.938× |
| 最慢链路 β < 1000 μs/块 | 7/7 | 1.135× | 0.958× |
| 块数 1 | 9/10 | 1.419× | 0.983× |
| 最慢链路 β ≥ 1000 μs/块 | 10/11 | 1.287× | 0.960× |
| 块数 3 | 1/1 | 1.174× | 1.048× |
| α < 200 μs | 3/3 | 1.210× | 1.063× |
| 块数 4 | 2/2 | 0.977× | 0.902× |
| 块数 5 | 1/1 | 1.138× | 0.915× |

## 未完成证明的场景

以下计时不参加速度比，仍计为门槛失败。

| 场景 | 方案 | 种子 | v2 状态 | v2 秒 | 候选秒 | 原始界 | 对偶界 | Gap |
|---|---|---:|---|---:|---:|---:|---:|---:|
| NDv2-expand | bare | 157 | optimal | 2.376 | 9.376 | -156600.0 | -163620.83333333334 | 4.483% |
| NDv2-expand | seed.joint | 157 | optimal | 2.376 | 9.367 | -156600.0 | -163788.61111111112 | 4.590% |
| NDv2-expand | seed.joint | 163 | optimal | 3.268 | 9.354 | -156400.0 | -164051.98107296068 | 4.893% |
| NDv2-expand | bare | 163 | optimal | 3.268 | 9.355 | -156600.0 | -162660.55555555556 | 3.870% |
| NDv2-expand | seed.joint | 167 | optimal | 2.846 | 9.321 | -156600.0 | -165100.2335164835 | 5.428% |
| NDv2-expand | bare | 167 | optimal | 2.846 | 9.418 | -156600.0 | -164840.02525252526 | 5.262% |

## 后端增量

在同一场景比较 bare 和冻结组合。大于 1 表示算子额外加速。

| 阶段 | 算子增量 | 实际动作 |
|---|---:|---:|
| 训练复评 | 0.904× | 853 |
| 验证 | 0.867× | 522 |
| 新配置测试 | 0.988× | 1427 |
| DGX2 留出测试 | 0.836× | 190 |

[输入计划](plan.json) · [初代算法](seed.json) · [训练反馈](seed-feedback.json) · [变异算法](mutant.json) · [冻结](freeze.json) · [测量记录](measurements.jsonl) · [审计](audit.json)

## 初代初筛 的训练反馈

| 算子 | 界变更 | 推理 | 动作 | 拦截 | 错误 | 回调 ms | 相对纯 MILP |
|---|---:|---:|---:|---:|---:|---:|---:|
| prop | 751 | 1500 | 112 | 0 | 0 | 28.0 | 1.016× |
| sepa | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.999× |
| branch | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.862× |

独立搜索诊断中，原生 575 节点、optimal，自定义 2740 节点、timelimit。已关闭对称、预求解、分离和启发式，时限 4 秒。

## 反馈后初筛 的训练反馈

| 算子 | 界变更 | 推理 | 动作 | 拦截 | 错误 | 回调 ms | 相对纯 MILP |
|---|---:|---:|---:|---:|---:|---:|---:|
| prop | 751 | 1500 | 112 | 0 | 0 | 30.4 | 0.847× |
| sepa | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.922× |
| branch | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.934× |

独立搜索诊断中，原生 575 节点、optimal，自定义 401 节点、optimal。已关闭对称、预求解、分离和启发式，时限 4 秒。

## 额外的分离器覆盖检查

[逐例原始记录](separation-diagnostic.json)。仅检查回调和同质量证明，不计入正式速度比。

| 代次 | 模型 | 推理 | 提交割 | 拦截 | 同质量证明 |
|---|---|---:|---:|---:|---:|
| seed | reference | 137 | 0 | 0 | 3/3 |
| seed | inventory | 67 | 0 | 0 | 3/3 |
| mutant | reference | 120 | 22 | 0 | 3/3 |
| mutant | inventory | 67 | 0 | 0 | 3/3 |

[延迟加载复核](deferred/report.md) 使用新的输入，单列统计，不参与主实验的选择。

## 初代初筛

| 场景 | 方案 | v2 秒 | 候选秒 | 速度比 | 有效种子数 | 状态 |
|---|---|---:|---:|---:|---:|---|
| Mesh-00a | bare | 0.7104 | 0.4922 | 1.443× | 0 | optimal |
| Mesh-01a | bare | 0.2071 | 0.1581 | 1.310× | 0 | optimal |
| DGX1-02a | bare | 0.5042 | 0.4021 | 1.254× | 0 | optimal |
| NDv2-03a | bare | 0.1940 | 0.1954 | 0.993× | 0 | optimal |
| Mesh-00a | seed.prop | 0.7104 | 0.4617 | 1.539× | 1 | optimal |
| Mesh-01a | seed.prop | 0.2071 | 0.1649 | 1.256× | 0 | optimal |
| DGX1-02a | seed.prop | 0.5042 | 0.4530 | 1.113× | 1 | optimal |
| NDv2-03a | seed.prop | 0.1940 | 0.1663 | 1.167× | 0 | optimal |
| Mesh-00a | seed.sepa | 0.7104 | 0.5060 | 1.404× | 0 | optimal |
| Mesh-01a | seed.sepa | 0.2071 | 0.1838 | 1.127× | 0 | optimal |
| DGX1-02a | seed.sepa | 0.5042 | 0.3844 | 1.312× | 0 | optimal |
| NDv2-03a | seed.sepa | 0.1940 | 0.1715 | 1.131× | 0 | optimal |
| Mesh-00a | seed.branch | 0.7104 | 0.6242 | 1.138× | 0 | optimal |
| Mesh-01a | seed.branch | 0.2071 | 0.2335 | 0.887× | 0 | optimal |
| DGX1-02a | seed.branch | 0.5042 | 0.4484 | 1.124× | 0 | optimal |
| NDv2-03a | seed.branch | 0.1940 | 0.1693 | 1.146× | 0 | optimal |
| Mesh-00a | seed.joint | 0.7104 | 0.4698 | 1.512× | 0 | optimal |
| Mesh-01a | seed.joint | 0.2071 | 0.1656 | 1.250× | 0 | optimal |
| DGX1-02a | seed.joint | 0.5042 | 0.4712 | 1.070× | 0 | optimal |
| NDv2-03a | seed.joint | 0.1940 | 0.1432 | 1.355× | 0 | optimal |

## 反馈后初筛

| 场景 | 方案 | v2 秒 | 候选秒 | 速度比 | 有效种子数 | 状态 |
|---|---|---:|---:|---:|---:|---|
| Mesh-00a | bare | 0.8184 | 0.4498 | 1.819× | 0 | optimal |
| Mesh-01a | bare | 0.2622 | 0.1759 | 1.491× | 0 | optimal |
| DGX1-02a | bare | 0.5405 | 0.4384 | 1.233× | 0 | optimal |
| NDv2-03a | bare | 0.2065 | 0.1899 | 1.087× | 0 | optimal |
| Mesh-00a | mutant.prop | 0.8184 | 0.4926 | 1.662× | 1 | optimal |
| Mesh-01a | mutant.prop | 0.2622 | 0.3683 | 0.712× | 0 | optimal |
| DGX1-02a | mutant.prop | 0.5405 | 0.4484 | 1.205× | 1 | optimal |
| NDv2-03a | mutant.prop | 0.2065 | 0.1573 | 1.313× | 0 | optimal |
| Mesh-00a | mutant.sepa | 0.8184 | 0.4566 | 1.793× | 0 | optimal |
| Mesh-01a | mutant.sepa | 0.2622 | 0.2105 | 1.246× | 0 | optimal |
| DGX1-02a | mutant.sepa | 0.5405 | 0.4756 | 1.136× | 0 | optimal |
| NDv2-03a | mutant.sepa | 0.2065 | 0.1991 | 1.037× | 0 | optimal |
| Mesh-00a | mutant.branch | 0.8184 | 0.5998 | 1.364× | 0 | optimal |
| Mesh-01a | mutant.branch | 0.2622 | 0.2204 | 1.190× | 0 | optimal |
| DGX1-02a | mutant.branch | 0.5405 | 0.4169 | 1.296× | 0 | optimal |
| NDv2-03a | mutant.branch | 0.2065 | 0.1571 | 1.315× | 0 | optimal |
| Mesh-00a | mutant.joint | 0.8184 | 0.4900 | 1.670× | 0 | optimal |
| Mesh-01a | mutant.joint | 0.2622 | 0.1843 | 1.423× | 0 | optimal |
| DGX1-02a | mutant.joint | 0.5405 | 0.4636 | 1.166× | 0 | optimal |
| NDv2-03a | mutant.joint | 0.2065 | 0.1680 | 1.229× | 0 | optimal |

## 训练复评

| 场景 | 方案 | v2 秒 | 候选秒 | 速度比 | 有效种子数 | 状态 |
|---|---|---:|---:|---:|---:|---|
| Mesh-00a | bare | 0.6125 | 0.5040 | 1.215× | 0 | optimal, optimal |
| Mesh-00b | bare | 0.7099 | 0.5992 | 1.185× | 0 | optimal, optimal |
| Mesh-01a | bare | 0.2143 | 0.1723 | 1.244× | 0 | optimal, optimal |
| Mesh-01b | bare | 0.2391 | 0.1782 | 1.341× | 0 | optimal, optimal |
| DGX1-02a | bare | 0.4914 | 0.4118 | 1.193× | 0 | optimal, optimal |
| DGX1-02b | bare | 0.5447 | 0.6402 | 0.851× | 0 | optimal, optimal |
| NDv2-03a | bare | 0.2051 | 0.2131 | 0.962× | 0 | optimal, optimal |
| NDv2-03b | bare | 0.2297 | 0.1921 | 1.196× | 0 | optimal, optimal |
| Mesh-04a | bare | 0.3243 | 0.2518 | 1.288× | 0 | optimal, optimal |
| Mesh-04b | bare | 0.2396 | 0.2021 | 1.186× | 0 | optimal, optimal |
| Mesh-05a | bare | 0.2767 | 0.2707 | 1.022× | 0 | optimal, optimal |
| Mesh-05b | bare | 0.2789 | 0.2619 | 1.065× | 0 | optimal, optimal |
| Mesh-06a | bare | 0.1894 | 0.1523 | 1.244× | 0 | optimal, optimal |
| Mesh-06b | bare | 0.2218 | 0.2008 | 1.104× | 0 | optimal, optimal |
| Mesh-07a | bare | 0.6003 | 0.4946 | 1.214× | 0 | optimal, optimal |
| Mesh-07b | bare | 0.4942 | 0.4067 | 1.215× | 0 | optimal, optimal |
| DGX1-08a | bare | 0.1792 | 0.1196 | 1.498× | 0 | optimal, optimal |
| DGX1-08b | bare | 0.2041 | 0.1385 | 1.473× | 0 | optimal, optimal |
| DGX1-09a | bare | 0.2223 | 0.1972 | 1.128× | 0 | optimal, optimal |
| DGX1-09b | bare | 0.2737 | 0.2273 | 1.204× | 0 | optimal, optimal |
| NDv2-10a | bare | 0.3473 | 0.3417 | 1.016× | 0 | optimal, optimal |
| NDv2-10b | bare | 0.3872 | 0.2958 | 1.309× | 0 | optimal, optimal |
| NDv2-11a | bare | 0.2178 | 0.2127 | 1.024× | 0 | optimal, optimal |
| NDv2-11b | bare | 0.2329 | 0.2245 | 1.037× | 0 | optimal, optimal |
| Mesh-00a | seed.joint | 0.6125 | 0.5530 | 1.108× | 0 | optimal, optimal |
| Mesh-00b | seed.joint | 0.7099 | 0.6477 | 1.096× | 0 | optimal, optimal |
| Mesh-01a | seed.joint | 0.2143 | 0.2055 | 1.043× | 0 | optimal, optimal |
| Mesh-01b | seed.joint | 0.2391 | 0.2212 | 1.081× | 0 | optimal, optimal |
| DGX1-02a | seed.joint | 0.4914 | 0.4180 | 1.175× | 0 | optimal, optimal |
| DGX1-02b | seed.joint | 0.5447 | 0.7653 | 0.712× | 0 | optimal, optimal |
| NDv2-03a | seed.joint | 0.2051 | 0.2665 | 0.769× | 0 | optimal, optimal |
| NDv2-03b | seed.joint | 0.2297 | 0.2209 | 1.040× | 0 | optimal, optimal |
| Mesh-04a | seed.joint | 0.3243 | 0.2684 | 1.208× | 0 | optimal, optimal |
| Mesh-04b | seed.joint | 0.2396 | 0.2184 | 1.097× | 0 | optimal, optimal |
| Mesh-05a | seed.joint | 0.2767 | 0.2960 | 0.935× | 0 | optimal, optimal |
| Mesh-05b | seed.joint | 0.2789 | 0.2741 | 1.018× | 0 | optimal, optimal |
| Mesh-06a | seed.joint | 0.1894 | 0.1744 | 1.086× | 0 | optimal, optimal |
| Mesh-06b | seed.joint | 0.2218 | 0.1814 | 1.223× | 0 | optimal, optimal |
| Mesh-07a | seed.joint | 0.6003 | 0.5208 | 1.153× | 0 | optimal, optimal |
| Mesh-07b | seed.joint | 0.4942 | 0.4627 | 1.068× | 0 | optimal, optimal |
| DGX1-08a | seed.joint | 0.1792 | 0.1858 | 0.964× | 0 | optimal, optimal |
| DGX1-08b | seed.joint | 0.2041 | 0.1595 | 1.279× | 0 | optimal, optimal |
| DGX1-09a | seed.joint | 0.2223 | 0.2456 | 0.905× | 0 | optimal, optimal |
| DGX1-09b | seed.joint | 0.2737 | 0.2372 | 1.154× | 0 | optimal, optimal |
| NDv2-10a | seed.joint | 0.3473 | 0.3370 | 1.031× | 0 | optimal, optimal |
| NDv2-10b | seed.joint | 0.3872 | 0.3270 | 1.184× | 0 | optimal, optimal |
| NDv2-11a | seed.joint | 0.2178 | 0.2118 | 1.028× | 0 | optimal, optimal |
| NDv2-11b | seed.joint | 0.2329 | 0.2010 | 1.158× | 0 | optimal, optimal |
| Mesh-00a | mutant.joint | 0.6125 | 0.5029 | 1.218× | 0 | optimal, optimal |
| Mesh-00b | mutant.joint | 0.7099 | 0.7077 | 1.003× | 0 | optimal, optimal |
| Mesh-01a | mutant.joint | 0.2143 | 0.1830 | 1.171× | 0 | optimal, optimal |
| Mesh-01b | mutant.joint | 0.2391 | 0.2398 | 0.997× | 0 | optimal, optimal |
| DGX1-02a | mutant.joint | 0.4914 | 0.4438 | 1.107× | 0 | optimal, optimal |
| DGX1-02b | mutant.joint | 0.5447 | 0.6659 | 0.818× | 0 | optimal, optimal |
| NDv2-03a | mutant.joint | 0.2051 | 0.3373 | 0.608× | 0 | optimal, optimal |
| NDv2-03b | mutant.joint | 0.2297 | 0.1828 | 1.257× | 0 | optimal, optimal |
| Mesh-04a | mutant.joint | 0.3243 | 0.2676 | 1.212× | 0 | optimal, optimal |
| Mesh-04b | mutant.joint | 0.2396 | 0.2495 | 0.960× | 0 | optimal, optimal |
| Mesh-05a | mutant.joint | 0.2767 | 0.2368 | 1.169× | 0 | optimal, optimal |
| Mesh-05b | mutant.joint | 0.2789 | 0.2999 | 0.930× | 0 | optimal, optimal |
| Mesh-06a | mutant.joint | 0.1894 | 0.2157 | 0.878× | 0 | optimal, optimal |
| Mesh-06b | mutant.joint | 0.2218 | 0.2341 | 0.948× | 0 | optimal, optimal |
| Mesh-07a | mutant.joint | 0.6003 | 0.5303 | 1.132× | 0 | optimal, optimal |
| Mesh-07b | mutant.joint | 0.4942 | 0.4474 | 1.105× | 0 | optimal, optimal |
| DGX1-08a | mutant.joint | 0.1792 | 0.1447 | 1.238× | 0 | optimal, optimal |
| DGX1-08b | mutant.joint | 0.2041 | 0.2156 | 0.946× | 0 | optimal, optimal |
| DGX1-09a | mutant.joint | 0.2223 | 0.1998 | 1.113× | 0 | optimal, optimal |
| DGX1-09b | mutant.joint | 0.2737 | 0.2478 | 1.104× | 0 | optimal, optimal |
| NDv2-10a | mutant.joint | 0.3473 | 0.3404 | 1.020× | 0 | optimal, optimal |
| NDv2-10b | mutant.joint | 0.3872 | 0.2703 | 1.433× | 0 | optimal, optimal |
| NDv2-11a | mutant.joint | 0.2178 | 0.2607 | 0.835× | 0 | optimal, optimal |
| NDv2-11b | mutant.joint | 0.2329 | 0.2722 | 0.855× | 0 | optimal, optimal |

## 验证

| 场景 | 方案 | v2 秒 | 候选秒 | 速度比 | 有效种子数 | 状态 |
|---|---|---:|---:|---:|---:|---|
| Mesh-00v | bare | 0.5712 | 0.4706 | 1.214× | 0 | optimal, optimal, optimal |
| Mesh-01v | bare | 0.2462 | 0.1857 | 1.326× | 0 | optimal, optimal, optimal |
| DGX1-02v | bare | 0.5339 | 0.4176 | 1.278× | 0 | optimal, optimal, optimal |
| Mesh-04v | bare | 0.3116 | 0.2649 | 1.176× | 0 | optimal, optimal, optimal |
| DGX1-09v | bare | 0.2319 | 0.2063 | 1.124× | 0 | optimal, optimal, optimal |
| NDv2-10v | bare | 0.4529 | 0.2946 | 1.537× | 0 | optimal, optimal, optimal |
| Mesh-00v | seed.joint | 0.5712 | 0.5606 | 1.019× | 0 | optimal, optimal, optimal |
| Mesh-01v | seed.joint | 0.2462 | 0.1834 | 1.342× | 0 | optimal, optimal, optimal |
| DGX1-02v | seed.joint | 0.5339 | 0.4785 | 1.116× | 0 | optimal, optimal, optimal |
| Mesh-04v | seed.joint | 0.3116 | 0.3108 | 1.002× | 0 | optimal, optimal, optimal |
| DGX1-09v | seed.joint | 0.2319 | 0.2208 | 1.050× | 0 | optimal, optimal, optimal |
| NDv2-10v | seed.joint | 0.4529 | 0.4100 | 1.105× | 0 | optimal, optimal, optimal |

## 新配置测试

| 场景 | 方案 | v2 秒 | 候选秒 | 速度比 | 有效种子数 | 状态 |
|---|---|---:|---:|---:|---:|---|
| Mesh-00x | bare | 0.6969 | 0.5742 | 1.214× | 0 | optimal, optimal, optimal |
| Mesh-01x | bare | 0.2917 | 0.2178 | 1.339× | 0 | optimal, optimal, optimal |
| DGX1-02x | bare | 0.4390 | 0.5920 | 0.741× | 0 | optimal, optimal, optimal |
| NDv2-03x | bare | 0.2325 | 0.2045 | 1.137× | 0 | optimal, optimal, optimal |
| Mesh-04x | bare | 0.2517 | 0.2245 | 1.121× | 0 | optimal, optimal, optimal |
| Mesh-05x | bare | 0.2821 | 0.2565 | 1.100× | 0 | optimal, optimal, optimal |
| Mesh-06x | bare | 0.1889 | 0.1772 | 1.066× | 0 | optimal, optimal, optimal |
| Mesh-07x | bare | 0.5608 | 0.4542 | 1.235× | 0 | optimal, optimal, optimal |
| DGX1-08x | bare | 0.1949 | 0.1499 | 1.300× | 0 | optimal, optimal, optimal |
| DGX1-09x | bare | 0.1980 | 0.1599 | 1.238× | 0 | optimal, optimal, optimal |
| NDv2-10x | bare | 0.3563 | 0.2870 | 1.241× | 0 | optimal, optimal, optimal |
| NDv2-11x | bare | 0.1974 | 0.1610 | 1.226× | 0 | optimal, optimal, optimal |
| Mesh-extra5 | bare | 0.3394 | 0.2730 | 1.243× | 0 | optimal, optimal, optimal |
| Mesh-slow | bare | 0.1922 | 0.1801 | 1.068× | 0 | infeasible, infeasible, infeasible |
| NDv2-expand | bare | 2.8461 | 9.3760 | — | 0 | timelimit, timelimit, timelimit |
| Mesh-00x | seed.joint | 0.6969 | 0.6491 | 1.074× | 0 | optimal, optimal, optimal |
| Mesh-01x | seed.joint | 0.2917 | 0.2292 | 1.273× | 0 | optimal, optimal, optimal |
| DGX1-02x | seed.joint | 0.4390 | 0.6259 | 0.701× | 0 | optimal, optimal, optimal |
| NDv2-03x | seed.joint | 0.2325 | 0.1860 | 1.250× | 0 | optimal, optimal, optimal |
| Mesh-04x | seed.joint | 0.2517 | 0.2143 | 1.174× | 0 | optimal, optimal, optimal |
| Mesh-05x | seed.joint | 0.2821 | 0.3206 | 0.880× | 0 | optimal, optimal, optimal |
| Mesh-06x | seed.joint | 0.1889 | 0.1423 | 1.328× | 0 | optimal, optimal, optimal |
| Mesh-07x | seed.joint | 0.5608 | 0.4936 | 1.136× | 0 | optimal, optimal, optimal |
| DGX1-08x | seed.joint | 0.1949 | 0.1397 | 1.396× | 0 | optimal, optimal, optimal |
| DGX1-09x | seed.joint | 0.1980 | 0.1559 | 1.270× | 0 | optimal, optimal, optimal |
| NDv2-10x | seed.joint | 0.3563 | 0.3005 | 1.186× | 0 | optimal, optimal, optimal |
| NDv2-11x | seed.joint | 0.1974 | 0.1577 | 1.251× | 0 | optimal, optimal, optimal |
| Mesh-extra5 | seed.joint | 0.3394 | 0.2982 | 1.138× | 0 | optimal, optimal, optimal |
| Mesh-slow | seed.joint | 0.1922 | 0.1772 | 1.085× | 0 | infeasible, infeasible, infeasible |
| NDv2-expand | seed.joint | 2.8461 | 9.3545 | — | 0 | timelimit, timelimit, timelimit |

## DGX2 留出测试

| 场景 | 方案 | v2 秒 | 候选秒 | 速度比 | 有效种子数 | 状态 |
|---|---|---:|---:|---:|---:|---|
| DGX2-h6 | bare | 2.6646 | 1.9925 | 1.337× | 0 | optimal, optimal, optimal |
| DGX2-h7 | bare | 0.6979 | 0.1288 | 5.417× | 0 | infeasible, infeasible, infeasible |
| DGX2-h8 | bare | 4.1336 | 3.5213 | 1.174× | 0 | optimal, optimal, optimal |
| DGX2-h6 | seed.joint | 2.6646 | 2.0863 | 1.277× | 0 | optimal, optimal, optimal |
| DGX2-h7 | seed.joint | 0.6979 | 0.2022 | 3.451× | 0 | infeasible, infeasible, infeasible |
| DGX2-h8 | seed.joint | 4.1336 | 3.6625 | 1.129× | 0 | optimal, optimal, optimal |
