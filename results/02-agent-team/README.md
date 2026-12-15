# 02 · Agent Team 多轮设计

[项目首页](../../README.md) · [开发迭代记录](../../DEVELOPMENT.md#agent) · [逐轮测量与发布状态](trials.csv)

团队在离线阶段提出模型或求解策略，控制器用 SCIP 求解并回到原模型核验。选中的求解包可离线运行。**需要复用结果时，优先查看 v2 和 v4 延迟加载复核。** v7 的联合候选保留用于研究，默认仍使用固定基线。

[团队配置](../../claude-milp-lab/teams/) · [编排器](../../claude-milp-lab/milp_lab/orchestrator.py) · [拓扑划分](../../claude-milp-lab/docs/topology-split.md) · [Studio](../../claude-milp-lab/docs/studio.md) · [精确团队方法](../../claude-milp-lab/docs/exact-team.md)

## 从自由提案到可复现的规则

| 试验 | 改动与验收结果 | 记录 |
| --- | --- | --- |
| 12 月 9 日早期团队 | NDv2 限时后无法比较完整求解时间。改按拓扑划分后，投影候选在变量映射和适用范围复核中被拒 | [首轮](../../claude-milp-lab/runs/exact-team/20261209T035549Z-0e4786cc/RESULTS.zh-CN.md) · [六角色](../../claude-milp-lab/runs/exact-team/20261209T040922Z-6c8b1c5e/RESULTS.zh-CN.md) · [投影](../../claude-milp-lab/runs/exact-team/20261209T081132Z-70add8a5/RESULTS.zh-CN.md) · [映射修复](../../claude-milp-lab/runs/exact-team/20261209T084024Z-5c056482/RESULTS.zh-CN.md) |
| 12 月 10 日规则编译 | 从已审查的三条专家规则选择并编译。团队 SCIP 时间为人工版的 0.981 倍，满足不超过 1.25 倍的预设要求 | [复现验收](../../claude-milp-lab/runs/exact-team/20261210T090503Z-58eb35c1/reproduction-report.md) · [测量](../../claude-milp-lab/runs/exact-team/20261210T090503Z-58eb35c1/expert-comparison/summary.json) |
| 迁移和参数选择 | 新拓扑先校验调度兼容性。单一参数方案未通过，特征选择器在 8 个新配置上达到 1.567× | [迁移](../../claude-milp-lab/runs/transfer-generalization/20261210T123147Z/report.md) · [固定参数](../../claude-milp-lab/runs/backend-tuning/expanded-v1/report.md) · [选择器](../../claude-milp-lab/runs/full-pipeline/20261210T135528Z-b66961bb/adaptive/report.md) |

## 12 月 14 日多轮设计

| 版本与设计 | 结果 | 证据 |
| --- | --- | --- |
| [v2 联合搜索](../../claude-milp-lab/docs/joint-v2.md) | 两轮分别未达标。复用 168 条训练复评并新增 120 条留出测量后，联合包通过 | [首轮](../../claude-milp-lab/runs/joint/20261214-103205-fdb6ae/dashboard.html) · [区间复验](../../claude-milp-lab/runs/joint/20261214-103952-c5724f/dashboard.html) · [最终报告](../../claude-milp-lab/runs/joint/20261214-104331-872941/report.md) |
| [v3 结构算子](../../claude-milp-lab/docs/operators-v3.md) | 强制启用变慢，自适应组未启用新算子 | [主测](../../claude-milp-lab/runs/operators/20261214-105446-b9d279/report.md) · [投影复评](../../claude-milp-lab/runs/operators/20261214-105446-b9d279/projection/report.md) |
| [v4 算子演化](../../claude-milp-lab/docs/evolution-v4.md) | 主测未通过。延迟编译分离与分支算子后，独立复核通过 | [主测](../../claude-milp-lab/runs/evolution/20261214-111524-43ad8e/report.md) · [复核](../../claude-milp-lab/runs/evolution/20261214-111524-43ad8e/deferred/report.md) |
| [v5 固定模型调后端](../../claude-milp-lab/docs/hard-backend-v5.md) | 二代传播器在 44 对测试上成本比 0.9297，保留基线 | [主测](../../claude-milp-lab/runs/hard-backend/20261214-115418-8ed14c/report.md) |
| [v6 自适应触发](../../claude-milp-lab/docs/adaptive-v6.md) | 16 对测试成本比 1.0547，区间跨 1。冷启动补试只用于训练诊断 | [主测](../../claude-milp-lab/runs/adaptive/20261214-140351-9154e8/report.md) · [补试](../../claude-milp-lab/runs/adaptive/20261214-140351-9154e8/repair.json) |
| [v7 联合设计](../../claude-milp-lab/docs/codesign-v7.md) | 13 个角色分两代设计。联合组完成 12/16 次证明，固定组 16/16 | [主测](../../claude-milp-lab/runs/codesign/20261214-143342-fb52e6/report.md) · [审计](../../claude-milp-lab/runs/codesign/20261214-143342-fb52e6/audit.json) · [离线入口](../../claude-milp-lab/runs/codesign/20261214-143342-fb52e6/release/README.md) |

[trials.csv](trials.csv) 的每行指向 `claude-milp-lab/runs/` 下一个固定目录。测量次数包括各阶段、种子和对照组，不能作为独立测试实例数相加。通过状态取自该轮审计，证明不可行与生成可行排程分列统计。

**演示材料**　[v6 方案与结果](../../outputs/TE-CCL_V6_Agent团队方案与结果.pptx) · [v6 框架](../../outputs/TE-CCL_V6_AgentTeam整体框架.png) · [v7 联合框架](../../outputs/TE-CCL_V7_AgentTeam联合优化框架.png)
