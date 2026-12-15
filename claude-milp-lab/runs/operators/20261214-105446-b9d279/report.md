# TE-CCL 结构算子实验

未达效果门槛，保留 v2。共 346 次测量，322 次最优、24 次不可行、0 次限时，0 行回调异常。

按训练选出的固定组合为 `milp.prop`，0 个局部区域有足够证据启用新算子。所有加速比的对照均为冻结的 v2。forced 强制启用候选，adaptive 仅在训练证据支持时启用。回退时的计时波动不属于算子收益。

| 集合 | 策略 | 完整场景 | 启用数 | 端到端速度比 |
|---|---|---:|---:|---:|
| 训练复评 | milp.prop | 24/24 | 24 | 0.915× |
| 训练复评 | milp.heur | 24/24 | 24 | 0.905× |
| 验证 | forced | 6/6 | 6 | 0.952× |
| 验证 | adaptive | 6/6 | 0 | 1.004× |
| 新配置测试 | forced | 14/14 | 14 | 0.881× |
| 新配置测试 | adaptive | 14/14 | 0 | 0.958× |
| 新拓扑测试 | forced | 3/3 | 3 | 0.982× |
| 新拓扑测试 | adaptive | 3/3 | 0 | 1.007× |

## 五类算子的初筛行为

统计包含单项与组合在两种模型上的调用，动作依次指固定变量、局部收界、提交割、接受解和完成分支。调用包含主动跳过。

| 算子 | 调用 | 动作 | 回调秒 | 异常 |
|---|---:|---:|---:|---:|
| presol | 24 | 31746 | 0.4266 | 0 |
| prop | 148265 | 686 | 0.2289 | 0 |
| sepa | 49 | 104 | 0.0966 | 0 |
| heur | 14 | 14 | 0.1193 | 0 |
| branch | 0 | 0 | 0.0000 | 0 |

每场景两个种子均同质量完成时，按双方耗时中位数之比计算，再取场景几何平均。包含建模、算子和原问题校验，不含进程启动。限时保留状态，不计完整证明速度比。

## 两个测试集合的固定组合分组

同一输入分别进入不同维度，场景数量不能跨维度合计。β 为每块传输时间，由实际链路吞吐量取倒数。各维度共同变化，分组仅作描述。

| 分组 | 同质量 / 总数 | 快于 v2 | 速度比 |
|---|---:|---:|---:|
| 拓扑 Mesh | 6/6 | 0 | 0.850× |
| 块数 2 | 5/5 | 1 | 0.919× |
| α ≥ 200 μs | 10/10 | 2 | 0.914× |
| 带宽倍率 ≥ 1 | 14/14 | 2 | 0.933× |
| 最慢链路 β < 1000 μs/块 | 5/5 | 0 | 0.885× |
| 块数 1 | 9/9 | 1 | 0.928× |
| α < 200 μs | 7/7 | 0 | 0.875× |
| 块数 3 | 1/1 | 0 | 0.732× |
| 块数 4 | 1/1 | 0 | 0.694× |
| 带宽倍率 < 1 | 3/3 | 0 | 0.751× |
| 最慢链路 β ≥ 1000 μs/块 | 12/12 | 2 | 0.903× |
| 拓扑 DGX1 | 4/4 | 0 | 0.851× |
| 拓扑 NDv2 | 4/4 | 2 | 0.962× |
| 块数 5 | 1/1 | 0 | 0.942× |
| 拓扑 DGX2 | 3/3 | 0 | 0.982× |

## 独立分支诊断

关闭对称处理、预求解、分离与启发式后，分支规则执行 2517 次，自定义和原生分别访问 2600 与 575 个节点。目标分别为 -52400.0 和 -52400.0。仅做回调覆盖检查，未计入泛化结果。[记录](branch-diagnostic.json)

## 训练复评

| 场景 | 组别 | 实际决策 | v2 秒 | 实验秒 | 速度比 | 状态 |
|---|---|---|---:|---:|---:|---|
| Mesh-00a | milp.prop | milp.prop | 0.880 | 0.995 | 0.884× | optimal / optimal |
| Mesh-00b | milp.prop | milp.prop | 0.828 | 0.928 | 0.892× | optimal / optimal |
| Mesh-01a | milp.prop | milp.prop | 0.275 | 0.285 | 0.967× | optimal / optimal |
| Mesh-01b | milp.prop | milp.prop | 0.261 | 0.310 | 0.841× | optimal / optimal |
| Mesh-02a | milp.prop | milp.prop | 0.122 | 0.115 | 1.060× | optimal / optimal |
| Mesh-02b | milp.prop | milp.prop | 0.146 | 0.170 | 0.861× | optimal / optimal |
| Mesh-03a | milp.prop | milp.prop | 0.119 | 0.154 | 0.769× | infeasible / infeasible |
| Mesh-03b | milp.prop | milp.prop | 0.179 | 0.221 | 0.812× | infeasible / infeasible |
| Mesh-04a | milp.prop | milp.prop | 0.405 | 0.493 | 0.821× | optimal / optimal |
| Mesh-04b | milp.prop | milp.prop | 0.573 | 0.620 | 0.924× | optimal / optimal |
| DGX1-05a | milp.prop | milp.prop | 0.472 | 0.572 | 0.825× | optimal / optimal |
| DGX1-05b | milp.prop | milp.prop | 0.535 | 0.629 | 0.851× | optimal / optimal |
| DGX1-06a | milp.prop | milp.prop | 0.169 | 0.173 | 0.975× | optimal / optimal |
| DGX1-06b | milp.prop | milp.prop | 0.179 | 0.214 | 0.836× | optimal / optimal |
| DGX1-07a | milp.prop | milp.prop | 0.208 | 0.223 | 0.930× | optimal / optimal |
| DGX1-07b | milp.prop | milp.prop | 0.295 | 0.300 | 0.981× | optimal / optimal |
| DGX1-08a | milp.prop | milp.prop | 0.606 | 0.631 | 0.961× | optimal / optimal |
| DGX1-08b | milp.prop | milp.prop | 0.676 | 0.619 | 1.091× | optimal / optimal |
| NDv2-09a | milp.prop | milp.prop | 0.253 | 0.282 | 0.896× | optimal / optimal |
| NDv2-09b | milp.prop | milp.prop | 0.240 | 0.281 | 0.852× | optimal / optimal |
| NDv2-10a | milp.prop | milp.prop | 0.267 | 0.211 | 1.266× | optimal / optimal |
| NDv2-10b | milp.prop | milp.prop | 0.299 | 0.372 | 0.805× | optimal / optimal |
| NDv2-11a | milp.prop | milp.prop | 0.445 | 0.451 | 0.986× | optimal / optimal |
| NDv2-11b | milp.prop | milp.prop | 0.474 | 0.462 | 1.025× | optimal / optimal |
| Mesh-00a | milp.heur | milp.heur | 0.880 | 1.041 | 0.845× | optimal / optimal |
| Mesh-00b | milp.heur | milp.heur | 0.828 | 0.799 | 1.037× | optimal / optimal |
| Mesh-01a | milp.heur | milp.heur | 0.275 | 0.344 | 0.800× | optimal / optimal |
| Mesh-01b | milp.heur | milp.heur | 0.261 | 0.278 | 0.941× | optimal / optimal |
| Mesh-02a | milp.heur | milp.heur | 0.122 | 0.111 | 1.098× | optimal / optimal |
| Mesh-02b | milp.heur | milp.heur | 0.146 | 0.156 | 0.933× | optimal / optimal |
| Mesh-03a | milp.heur | milp.heur | 0.119 | 0.134 | 0.882× | infeasible / infeasible |
| Mesh-03b | milp.heur | milp.heur | 0.179 | 0.233 | 0.769× | infeasible / infeasible |
| Mesh-04a | milp.heur | milp.heur | 0.405 | 0.480 | 0.844× | optimal / optimal |
| Mesh-04b | milp.heur | milp.heur | 0.573 | 0.632 | 0.906× | optimal / optimal |
| DGX1-05a | milp.heur | milp.heur | 0.472 | 0.493 | 0.957× | optimal / optimal |
| DGX1-05b | milp.heur | milp.heur | 0.535 | 0.667 | 0.801× | optimal / optimal |
| DGX1-06a | milp.heur | milp.heur | 0.169 | 0.224 | 0.756× | optimal / optimal |
| DGX1-06b | milp.heur | milp.heur | 0.179 | 0.166 | 1.080× | optimal / optimal |
| DGX1-07a | milp.heur | milp.heur | 0.208 | 0.244 | 0.851× | optimal / optimal |
| DGX1-07b | milp.heur | milp.heur | 0.295 | 0.344 | 0.857× | optimal / optimal |
| DGX1-08a | milp.heur | milp.heur | 0.606 | 0.626 | 0.969× | optimal / optimal |
| DGX1-08b | milp.heur | milp.heur | 0.676 | 0.721 | 0.938× | optimal / optimal |
| NDv2-09a | milp.heur | milp.heur | 0.253 | 0.300 | 0.844× | optimal / optimal |
| NDv2-09b | milp.heur | milp.heur | 0.240 | 0.276 | 0.869× | optimal / optimal |
| NDv2-10a | milp.heur | milp.heur | 0.267 | 0.282 | 0.949× | optimal / optimal |
| NDv2-10b | milp.heur | milp.heur | 0.299 | 0.335 | 0.894× | optimal / optimal |
| NDv2-11a | milp.heur | milp.heur | 0.445 | 0.405 | 1.098× | optimal / optimal |
| NDv2-11b | milp.heur | milp.heur | 0.474 | 0.515 | 0.919× | optimal / optimal |

## 验证

| 场景 | 组别 | 实际决策 | v2 秒 | 实验秒 | 速度比 | 状态 |
|---|---|---|---:|---:|---:|---|
| Mesh-00v | forced | milp.prop | 0.632 | 0.663 | 0.954× | optimal / optimal |
| Mesh-02v | forced | milp.prop | 0.126 | 0.141 | 0.893× | optimal / optimal |
| DGX1-05v | forced | milp.prop | 0.429 | 0.458 | 0.938× | optimal / optimal |
| DGX1-07v | forced | milp.prop | 0.166 | 0.170 | 0.981× | optimal / optimal |
| NDv2-09v | forced | milp.prop | 0.176 | 0.182 | 0.970× | optimal / optimal |
| NDv2-11v | forced | milp.prop | 0.293 | 0.300 | 0.979× | optimal / optimal |
| Mesh-00v | adaptive | milp+lean | 0.632 | 0.658 | 0.961× | optimal / optimal |
| Mesh-02v | adaptive | default | 0.126 | 0.156 | 0.804× | optimal / optimal |
| DGX1-05v | adaptive | milp+combine | 0.429 | 0.419 | 1.024× | optimal / optimal |
| DGX1-07v | adaptive | default | 0.166 | 0.148 | 1.123× | optimal / optimal |
| NDv2-09v | adaptive | default | 0.176 | 0.153 | 1.155× | optimal / optimal |
| NDv2-11v | adaptive | default | 0.293 | 0.295 | 0.994× | optimal / optimal |

## 新配置测试

| 场景 | 组别 | 实际决策 | v2 秒 | 实验秒 | 速度比 | 状态 |
|---|---|---|---:|---:|---:|---|
| Mesh-00x | forced | milp.prop | 0.507 | 0.559 | 0.907× | optimal / optimal |
| Mesh-01x | forced | milp.prop | 0.240 | 0.253 | 0.949× | optimal / optimal |
| Mesh-02x | forced | milp.prop | 0.144 | 0.197 | 0.732× | optimal / optimal |
| Mesh-03x | forced | milp.prop | 0.146 | 0.211 | 0.694× | infeasible / infeasible |
| Mesh-04x | forced | milp.prop | 0.541 | 0.592 | 0.914× | optimal / optimal |
| DGX1-05x | forced | milp.prop | 0.523 | 0.558 | 0.938× | optimal / optimal |
| DGX1-06x | forced | milp.prop | 0.186 | 0.212 | 0.878× | optimal / optimal |
| DGX1-07x | forced | milp.prop | 0.206 | 0.259 | 0.794× | optimal / optimal |
| DGX1-08x | forced | milp.prop | 0.498 | 0.621 | 0.802× | optimal / optimal |
| NDv2-09x | forced | milp.prop | 0.217 | 0.187 | 1.159× | optimal / optimal |
| NDv2-10x | forced | milp.prop | 0.186 | 0.242 | 0.767× | optimal / optimal |
| NDv2-11x | forced | milp.prop | 0.356 | 0.339 | 1.051× | optimal / optimal |
| Mesh-5chunks | forced | milp.prop | 0.303 | 0.322 | 0.942× | optimal / optimal |
| NDv2-chassis2 | forced | milp.prop | 3.150 | 3.431 | 0.918× | optimal / optimal |
| Mesh-00x | adaptive | milp+lean | 0.507 | 0.518 | 0.980× | optimal / optimal |
| Mesh-01x | adaptive | default | 0.240 | 0.235 | 1.021× | optimal / optimal |
| Mesh-02x | adaptive | default | 0.144 | 0.162 | 0.891× | optimal / optimal |
| Mesh-03x | adaptive | default | 0.146 | 0.153 | 0.959× | infeasible / infeasible |
| Mesh-04x | adaptive | default | 0.541 | 0.534 | 1.013× | optimal / optimal |
| DGX1-05x | adaptive | milp+combine | 0.523 | 0.485 | 1.078× | optimal / optimal |
| DGX1-06x | adaptive | default | 0.186 | 0.225 | 0.827× | optimal / optimal |
| DGX1-07x | adaptive | default | 0.206 | 0.199 | 1.033× | optimal / optimal |
| DGX1-08x | adaptive | default | 0.498 | 0.569 | 0.875× | optimal / optimal |
| NDv2-09x | adaptive | default | 0.217 | 0.229 | 0.949× | optimal / optimal |
| NDv2-10x | adaptive | default | 0.186 | 0.247 | 0.750× | optimal / optimal |
| NDv2-11x | adaptive | default | 0.356 | 0.339 | 1.050× | optimal / optimal |
| Mesh-5chunks | adaptive | default | 0.303 | 0.274 | 1.107× | optimal / optimal |
| NDv2-chassis2 | adaptive | default | 3.150 | 3.292 | 0.957× | optimal / optimal |

## 新拓扑测试

| 场景 | 组别 | 实际决策 | v2 秒 | 实验秒 | 速度比 | 状态 |
|---|---|---|---:|---:|---:|---|
| DGX2-6 | forced | milp.prop | 2.890 | 2.987 | 0.967× | optimal / optimal |
| DGX2-7 | forced | milp.prop | 0.723 | 0.729 | 0.991× | infeasible / infeasible |
| DGX2-8 | forced | milp.prop | 4.181 | 4.237 | 0.987× | optimal / optimal |
| DGX2-6 | adaptive | default | 2.890 | 2.939 | 0.983× | optimal / optimal |
| DGX2-7 | adaptive | default | 0.723 | 0.709 | 1.020× | infeasible / infeasible |
| DGX2-8 | adaptive | default | 4.181 | 4.111 | 1.017× | optimal / optimal |

[算子程序](programs.json) · [冻结记录](freeze.json) · [输入参数](plan.json) · [逐行测量](measurements.jsonl) · [分组](breakdown.json) · [审计](audit.json)

[第二轮独立投影实验](projection/report.md) 使用另一批输入，成绩单列。
