# 延迟加载复核

使用第二代 Separator 与 Branching Rule，按 SCIP 请求编译。关闭额外传播器。18 个独立输入，162 次测量。通过全部稳定性门槛。不改动主实验冻结结果。

| 集合 | 组别 | 胜出 / 总数 | 相对 v2 | 最差 | 逐种子 | 有效动作 |
|---|---|---:|---:|---:|---|---:|
| validation | bare | 4/4 | 1.211× | 1.070× | 0.875×, 1.315×, 1.271× | 0 |
| validation | deferred | 3/4 | 1.090× | 0.838× | 1.065×, 1.183×, 1.105× | 10 |
| configuration_test | bare | 10/11 | 1.179× | 0.999× | 1.186×, 1.199×, 1.238× | 0 |
| configuration_test | deferred | 10/11 | 1.207× | 0.874× | 1.226×, 1.157×, 1.239× | 11 |
| topology_test | bare | 3/3 | 2.109× | 1.325× | 2.164×, 2.332×, 1.892× | 0 |
| topology_test | deferred | 3/3 | 1.952× | 1.274× | 2.405×, 1.812×, 1.893× | 0 |

## 测试速度比的构成

验证集不进入下表。同质量证明包括双方均证明不可行的场景。单独列出仅双方最优的结果，以便判断实际可行调度任务的收益。

| 范围 | 同质量 | 速度比 | 仅最优 | 仅最优速度比 |
|---|---:|---:|---:|---:|
| 所有测试 | 14 | 1.338× | 13 | 1.223× |
| DGX2 | 3 | 1.952× | 2 | 1.316× |

此批没有测试双机箱 NDv2。该配置在主实验中有超时记录，默认外层入口保留 v2。

| 场景 | 组别 | v2 秒 | 实验秒 | 速度比 | 状态 |
|---|---|---:|---:|---:|---|
| Mesh-validation-0 | bare | 0.2641 | 0.2173 | 1.216× | optimal, optimal, optimal |
| Mesh-validation-1 | bare | 0.2776 | 0.2595 | 1.070× | optimal, optimal, optimal |
| DGX1-validation-2 | bare | 0.4645 | 0.3887 | 1.195× | optimal, optimal, optimal |
| NDv2-validation-3 | bare | 0.2335 | 0.1685 | 1.386× | optimal, optimal, optimal |
| Mesh-validation-0 | deferred | 0.2641 | 0.2270 | 1.163× | optimal, optimal, optimal |
| Mesh-validation-1 | deferred | 0.2776 | 0.3313 | 0.838× | optimal, optimal, optimal |
| DGX1-validation-2 | deferred | 0.4645 | 0.3916 | 1.186× | optimal, optimal, optimal |
| NDv2-validation-3 | deferred | 0.2335 | 0.1910 | 1.223× | optimal, optimal, optimal |
| Mesh-configuration_test-0 | bare | 0.2324 | 0.1743 | 1.333× | optimal, optimal, optimal |
| Mesh-configuration_test-1 | bare | 0.4666 | 0.3806 | 1.226× | optimal, optimal, optimal |
| Mesh-configuration_test-2 | bare | 0.2438 | 0.2433 | 1.002× | optimal, optimal, optimal |
| Mesh-configuration_test-3 | bare | 0.2227 | 0.2187 | 1.018× | optimal, optimal, optimal |
| Mesh-configuration_test-4 | bare | 0.3473 | 0.2845 | 1.220× | optimal, optimal, optimal |
| DGX1-configuration_test-5 | bare | 0.2050 | 0.1206 | 1.700× | optimal, optimal, optimal |
| DGX1-configuration_test-6 | bare | 0.5637 | 0.4986 | 1.131× | optimal, optimal, optimal |
| DGX1-configuration_test-7 | bare | 0.1971 | 0.1826 | 1.079× | optimal, optimal, optimal |
| NDv2-configuration_test-8 | bare | 0.1730 | 0.1731 | 0.999× | optimal, optimal, optimal |
| NDv2-configuration_test-9 | bare | 0.3506 | 0.2985 | 1.175× | optimal, optimal, optimal |
| NDv2-configuration_test-10 | bare | 0.2027 | 0.1648 | 1.230× | optimal, optimal, optimal |
| Mesh-configuration_test-0 | deferred | 0.2324 | 0.1699 | 1.368× | optimal, optimal, optimal |
| Mesh-configuration_test-1 | deferred | 0.4666 | 0.3811 | 1.224× | optimal, optimal, optimal |
| Mesh-configuration_test-2 | deferred | 0.2438 | 0.2789 | 0.874× | optimal, optimal, optimal |
| Mesh-configuration_test-3 | deferred | 0.2227 | 0.2099 | 1.061× | optimal, optimal, optimal |
| Mesh-configuration_test-4 | deferred | 0.3473 | 0.2861 | 1.214× | optimal, optimal, optimal |
| DGX1-configuration_test-5 | deferred | 0.2050 | 0.1247 | 1.644× | optimal, optimal, optimal |
| DGX1-configuration_test-6 | deferred | 0.5637 | 0.4738 | 1.190× | optimal, optimal, optimal |
| DGX1-configuration_test-7 | deferred | 0.1971 | 0.1561 | 1.262× | optimal, optimal, optimal |
| NDv2-configuration_test-8 | deferred | 0.1730 | 0.1475 | 1.173× | optimal, optimal, optimal |
| NDv2-configuration_test-9 | deferred | 0.3506 | 0.3433 | 1.021× | optimal, optimal, optimal |
| NDv2-configuration_test-10 | deferred | 0.2027 | 0.1431 | 1.416× | optimal, optimal, optimal |
| DGX2-topology_test-0 | bare | 2.7245 | 2.0522 | 1.328× | optimal, optimal, optimal |
| DGX2-topology_test-1 | bare | 0.7049 | 0.1323 | 5.329× | infeasible, infeasible, infeasible |
| DGX2-topology_test-2 | bare | 4.1296 | 3.1159 | 1.325× | optimal, optimal, optimal |
| DGX2-topology_test-0 | deferred | 2.7245 | 2.0051 | 1.359× | optimal, optimal, optimal |
| DGX2-topology_test-1 | deferred | 0.7049 | 0.1641 | 4.297× | infeasible, infeasible, infeasible |
| DGX2-topology_test-2 | deferred | 4.1296 | 3.2419 | 1.274× | optimal, optimal, optimal |
