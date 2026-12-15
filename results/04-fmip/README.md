# 04 · FMIP 全时域预测

[项目首页](../../README.md) · [开发迭代记录](../../DEVELOPMENT.md#fmip) · [两轮逐例对照](comparison.csv)

给定时域后，FMIP 同时预测各时隙的二元发送变量。预测可行就直接交付，否则用 Predict-and-Search 缩小 SCIP 的搜索范围。受限子问题无解不能证明原时域不可行。对照组 Gen 是 [ScheduleGen 单步起排加价值搜索](../03-schedulegen/README.md)。

## 相同的 96 例，分两轮计时

| 试验 | 裸预测可行 / 最短 | 接 SCIP 可行 / 最短 | 同轮 Gen 最短 | 两者共同交付 | FMIP 组合耗时 ÷ Gen 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [轻量适配，40 轮](../../teccl-schedule-gen/fmip_teccl/RESULTS.md) | 38 / 34 | 94 / 94 | 96 | 94 | 9.47× |
| [论文配置，300 轮](../../teccl-schedule-gen/fmip_paper/RESULTS.md) | 76 / 76 | 95 / 95 | 96 | 95 | 125.73× |

每组对照均为本机 CPU 上的 4–9 卡直连 AllGather。每例运行三次，取代表耗时和排程。上表最后一列先在共同交付的每个实例上相除，再取中位数。**比值越大，表示 Gen 算出排程越快。** [comparison.csv](comparison.csv) 的空时隙表示未交付，失败耗时保留，但不填配对比值。

- **轻量版**使用 3 轮消息传递、32 维隐藏层。FMIP 接 SCIP 和 Gen 的全体耗时中位数分别为 59.99 和 5.94 ms。[代码与命令](../../teccl-schedule-gen/fmip_teccl/README.md) · [训练](../../teccl-schedule-gen/fmip_teccl/outputs/training.json) · [逐例数据](../../teccl-schedule-gen/fmip_teccl/outputs/cases.csv) · [冲突分析](../../teccl-schedule-gen/fmip_teccl/outputs/diagnosis.json)
- **论文配置版**使用作者的 12 层、64 维 MILPGCN，在本地训练 300 轮，验证集选中第 190 轮。组合与 Gen 中位数为 912.77 和 6.87 ms。组合唯一未交付的是 [stress-24](../../teccl-schedule-gen/fmip_paper/outputs/verified/stress-24.json)。[代码与命令](../../teccl-schedule-gen/fmip_paper/README.md) · [选模](../../teccl-schedule-gen/fmip_paper/outputs/selection.json) · [逐例数据](../../teccl-schedule-gen/fmip_paper/outputs/cases.csv) · [核验](../../teccl-schedule-gen/fmip_paper/outputs/audit.json)
- **紧凑 SCIP 对照**在论文配置这轮达到 94/96 最短，全部尝试中位数 34.14 ms。与组合共同完成的 94 例中，紧凑 SCIP 每例都更快。组合的网络推理与引导采样阶段占总耗时的中位数为 96.57%，含输入转换与可行性检查。

## 只在理论下界尝试一次时域

[单步脚本](../../teccl-schedule-gen/fmip_paper/one_step.py) 固定种子 42，不接 SCIP，不尝试更长时域。下表统计可行数。96 例中有 3 例的下界严格小于最短时域。[逐例记录](../../teccl-schedule-gen/fmip_paper/outputs/one_step.json)

| 集合 | 单步无引导 | 单步有引导 | 12 步有引导 |
| --- | ---: | ---: | ---: |
| 随机 60 例 | 10 | 11 | 53 |
| 原生 4 例 | 1 | 1 | 4 |
| 压力 32 例 | 0 | 0 | 8 |
| 全部 96 例 | 11 | 12 | 65 |

主表中的裸预测允许继续尝试更长时域，因此其 76 例与这里的 65 例分开报告。

[全时域建模与排程](../../teccl-schedule-gen/slides/FMIP_全时域建模与排程求解.pptx) · [FMIP 与 ScheduleGen 对比](../../teccl-schedule-gen/slides/FMIP与ScheduleGen调度方式对比.pptx)
