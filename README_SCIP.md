# TE-CCL SCIP 运行说明

## 重要更正：保留上游的 GPU 0 交换机语义

本任务应原样复现 TE-CCL。原代码将 NDv2 节点 0 当作交换机，其余 15 个节点是需求端点，因此 AllGather 有 15×14=210 个非本地接收需求。此前将节点 0 改成 GPU 并称上游“漏掉 30 个需求”是错误判断，已撤回并恢复 `teccl/topologies/ndv2.py`，该文件与 origin/main 内容一致。

此前覆盖 240 个需求的调度和“8+2 时隙”的最优性证明属于擅自修改后的另一模型，不能作为原始 TE-CCL 的验证或性能对比。`results/ndv2_allgather/model_001.*`、该目录的旧 schedule.json，以及 `results/github_comparison/audit.json` 均为已作废的对照证据，保留仅供追溯；旧 audit_github_results.py 已停用。summary.json 的对应记录也已标明失效。不要把旧的 123.36 秒直接作为原配置的 SCIP 性能结论。

## 当前正确的复现配置

输入：`scip_inputs/ndv2_upstream_slow.json`。
输出：`results/ndv2_upstream_slow/`。

配置来自上游 `teccl/examples/sample_inputs/ndv2_sample.json`：双机箱、每块 0.0625 GB、慢链路时隙、PAPER 目标、自动估计时隙数、迭代搜索、GPU 0 为交换机、switch_copy=true，保留原可行性容差与 Gap。只修改输出路径，并将每次优化的时间上限从 2 小时设为 120 秒。Gurobi 专用调参没有精确 SCIP 等价项，使用 SCIP 默认策略；详细记录在 model_NNN.json。

```powershell
cd D:\teccl\TE-CCL-main
.\run_scip.ps1 ndv2_upstream_slow
```

旧命令 `.\run_scip.ps1 ndv2_allgather` 现在也转到上述原模型复现，以免覆盖历史替代模型。

每次子问题输出 `.cip` 原生模型、`.sol` 可行解和 `.json` 状态/原始约束检查，最终调度为 schedule.json。单次子问题若因找到第一份可行解停止，会显示 sollimit；这不同于整个迭代搜索已证明最短时隙。

## 环境和实现

- 源码：https://github.com/microsoft/TE-CCL，origin/main 提交 c128bf241e5b8bf6ce816b2fe5b8000baacb7c44。
- WSL Ubuntu-22.04，Python 3.10.12，PySCIPOpt 6.3.0，SCIP 10.0.2，SoPlex 8.0.2。
- Python 包目录：/mnt/d/teccl/wsl-packages。Windows 原生模块被系统策略拦截，未更改安全设置。
- `teccl/scip_backend.py` 适配原项目用到的建模接口；二元 max/min 使用精确线性约束，一般 max/min 使用指示约束。无需 Gurobi 许可证。
- 小规模 Mesh 的 AllGather、AlltoAll 及 TOTAL_DEMAND 用例仍保留，均已求得最优解；它们不是 NDv2 的直接对照组。
- verify_scip.py 的独立回放只适用于无交换机模型，不能用它验证原始 NDv2；原始模型使用 SCIP 原始约束校验及需求集合检查。
- 模型预测的通信完成时间不是 GPU 实测时间。

## 原模型重跑结果（更正后）

`results/ndv2_upstream_slow/comparison.json` 是当前有效比较。

| 项目 | GitHub Slow/1GB | SCIP 原模型 |
|---|---:|---:|
| 交换机节点 | 0 | 0 |
| 需求节点 | 1–15 | 1–15 |
| 非本地接收需求 | 210 | 210，集合完全相同 |
| 时隙长度 | 5 ms | 5 ms |
| 完成时隙数 | 10 | 10 |
| 通信完成时间 | 50 ms | 50 ms |
| 上游带宽字段 | 20 GB/s | 20 GB/s |

具体传输路径不同，以上目标指标一致。带宽字段按上游公式原样输出，不修改它的统计口径。

SCIP model_001 找到完成时间为 10 个时隙的可行解，原始约束校验通过；model_005 在 10 个建模时隙下使用上游 use_one_less_epoch 约束，要求所有需求在第 9 个时隙末完成，返回 infeasible。因此原模型的最短完成时间为 10 个时隙。该证明没有加入任何人工推导的目标下界。

本次 SCIP 六个子问题优化时间合计 41.6193 秒，调度器总耗时 51.3079 秒（含建模、搜索及诊断文件输出）；GitHub 存档记录 4.5802 秒。机器、求解器默认策略和诊断输出仍不同，不将这个时间比值当作同机纯求解器基准。
