# 03 · ScheduleGen 逐时隙决策

[项目首页](../../README.md) · [开发迭代记录](../../DEVELOPMENT.md#schedule) · [96 例逐项对照](decisions.csv) · [实验总报告](../../teccl-schedule-gen/TE-CCL联合决策模型_实验总报告.md)

每个通信时隙，策略读取拓扑、各卡持有的数据块和在途数据，选择一组并发发送动作。执行后更新状态，直到全部需求完成。**单步起排**指每个时隙做一次网络预测。FMIP 的单步试验一次预测整个给定时域，见[独立对照](../04-fmip/README.md)。

## 4–9 卡主测

同一批 60 个随机、4 个原生和 32 个有向压力实例。可行表示交付完整合法排程，最短表示时隙数等于独立参考值。两列均以 96 为分母。

| 实现 | 可行 | 最短 | 记录 |
| --- | ---: | ---: | --- |
| [v1 行为克隆和流匹配](../../teccl-schedule-gen/policy.py) | 各 96 | 93 / 94 | [按集合统计](../../teccl-schedule-gen/runs/results.json) |
| [v2 联合动作](../../teccl-schedule-gen/v2/infer.py) | 直接生成 43，重采样 86 | 41 / 64 | [结果](../../teccl-schedule-gen/v2/README.md) · [轨迹](../../teccl-schedule-gen/v2/outputs_full/cases.jsonl) |
| [v3 等权匹配和硬约束流匹配](../../teccl-schedule-gen/v3/project.py) | 各 96 | 67 / 93 | [设计](../../teccl-schedule-gen/v3/README.md) · [轨迹](../../teccl-schedule-gen/v3/outputs/cases.jsonl) |
| [单步起排和前瞻搜索](../../teccl-schedule-gen/value/search.py) | 各 96 | 仅单步 93，下界排序 95，价值排序 96 | [消融报告](../../teccl-schedule-gen/value/RESULTS.md) · [复核](../../teccl-schedule-gen/value/outputs/audit.json) |

[decisions.csv](decisions.csv) 中从 `v1_bc` 到 `value_search` 的数值都是时隙数，空格代表未交付。最后三列用价值搜索试验**同轮重测**的 v3 作对照。v3 初测耗时中位数为 14.56 ms，重测为 14.48 ms。价值搜索为 5.50 ms。逐例取比再取中位数为 2.60×。

推理缩短到一步带来了主要时间收益。价值网络将最短排程从下界搜索的 95 例提高到 96 例，差异出现在 [stress-24](../../teccl-schedule-gen/value/outputs/main/stress-24.json)，15 个时隙缩至 13 个。

## 规模与边界

| 测试 | 16 卡可行 / 最短 | 32 卡可行 / 最短 | 64 卡可行 / 最短 | 证据 |
| --- | --- | --- | --- | --- |
| 每卡 1 块，每档 6 例 | 6 / 4 | 6 / 6 | 6 / 5 | [18 例](../../teccl-schedule-gen/scale/results/cases.csv) |
| 每卡 2、4、8 块，每档 18 例 | 18 / 18 | 11 / 10 | 2 / 1 | [54 例](../../teccl-schedule-gen/scale/results/multi/cases.csv) · [汇总](../../teccl-schedule-gen/scale/results/multi/summary.json) |

多块主测限每例 60 秒、额外虚拟内存 2.5 GiB。直接 MILP 未交付完整排程，没有共同样本可算速度比。挑选 8 个超时实例延长至 180 秒后 6 个达到最短，另 2 个触及内存限制。

价值搜索另抽测 26 个大图，最短数从 22 增至 25，逐例耗时比中位数 2.77×。[16 卡双向环每卡两块](../../teccl-schedule-gen/value/outputs/scale/16-ring-c2.json) 从 15 退至 16 个时隙。可选的 [guard](../../teccl-schedule-gen/value/outputs/guard.json) 在该例恢复到 15 个时隙，代价是额外运行原 v3。

## 复现资料

- [基础训练集 200 例](../../teccl-schedule-gen/data/train.jsonl) · [增强训练集 400 例](../../teccl-schedule-gen/v2/extra/train.jsonl) · [正式压力集 32 例](../../teccl-schedule-gen/stress32/stress.jsonl)。`stress_data` 属于早期试验。
- [动作权重](../../teccl-schedule-gen/v2/outputs_full/selected.pt) · [价值网络权重](../../teccl-schedule-gen/value/outputs/critic.pt) · [推理与评测命令](../../teccl-schedule-gen/value/README.md) · [规模评测](../../teccl-schedule-gen/scale/README.md)
- [训练与推理图](../../teccl-schedule-gen/slides/TE-CCL_V3_训练与推理架构图.png) · [模型与结果](../../teccl-schedule-gen/slides/TE-CCL_V3_模型架构与实验结果.pptx) · [专家训练与 16 卡推理](../../teccl-schedule-gen/slides/TE-CCL_V3_专家训练与16卡推理.pptx)
