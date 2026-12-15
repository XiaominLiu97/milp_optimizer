# TE-CCL 优化实验

## 按任务查找

| 任务 | 代码与方法 | 实验记录 |
| --- | --- | --- |
| 多 Agent 评测与精确重构 | [MILP Lab](claude-milp-lab/README.md) · [Studio](claude-milp-lab/docs/studio.md) | [拓扑划分](claude-milp-lab/docs/topology-split.md) |
| v2 联合搜索 | [建模与 SCIP 策略](claude-milp-lab/docs/joint-v2.md) | [配对评测](claude-milp-lab/runs/joint/20261214-104331-872941/report.md) |
| v3 结构算子 | [算子设计](claude-milp-lab/docs/operators-v3.md) | [算子对照](claude-milp-lab/runs/operators/20261214-105446-b9d279/report.md) |
| v4 算子演化 | [演化流程](claude-milp-lab/docs/evolution-v4.md) | [延迟加载复核](claude-milp-lab/runs/evolution/20261214-111524-43ad8e/deferred/report.md) |
| v5 难例优化 | [后端设计](claude-milp-lab/docs/hard-backend-v5.md) | [难例评测](claude-milp-lab/runs/hard-backend/20261214-115418-8ed14c/report.md) |
| v6 自适应求解 | [回调与触发策略](claude-milp-lab/docs/adaptive-v6.md) | [自适应评测](claude-milp-lab/runs/adaptive/20261214-140351-9154e8/report.md) |
| v7 联合设计 | [四组对照](claude-milp-lab/docs/codesign-v7.md) · [离线求解](claude-milp-lab/runs/codesign/20261214-143342-fb52e6/release/README.md) | [联合评测](claude-milp-lab/runs/codesign/20261214-143342-fb52e6/report.md) |
| 学习式调度 | [ScheduleGen](teccl-schedule-gen/README.md) · [硬约束](teccl-schedule-gen/v3/README.md) · [价值网络](teccl-schedule-gen/value/README.md) · [FMIP](teccl-schedule-gen/fmip_paper/README.md) | [实验总报告](teccl-schedule-gen/TE-CCL联合决策模型_实验总报告.md) |

## 获取代码

[main](https://github.com/XiaominLiu97/milp_optimizer/tree/main) 保存 Agent 和调度模型。[teccl-scip](https://github.com/XiaominLiu97/milp_optimizer/tree/teccl-scip) 保留 TE-CCL 的独立提交历史，包含 SCIP 后端、AllGather 优化和[复现说明](https://github.com/XiaominLiu97/milp_optimizer/blob/teccl-scip/README_SCIP.md)。以下命令将两个分支放到实验脚本使用的目录中。

```bash
git clone --single-branch -b main https://github.com/XiaominLiu97/milp_optimizer.git
cd milp_optimizer
git clone --single-branch -b teccl-scip https://github.com/XiaominLiu97/milp_optimizer.git TE-CCL-main
```

- 本仓库保存实验源码、测试、选定的权重、冻结求解包和评测记录。虚拟环境、私有网关配置、原始会话、训练中间检查点和大部分运行日志保留在本机。
- `teccl-schedule-gen/fmip_ref/` 使用 [FMIP](https://github.com/Lhongpei/FMIP/tree/38744b33dc1f2254c5e012eb6596ba56eb310d7a) 的独立检出。环境与安装步骤见 [FMIP 适配说明](teccl-schedule-gen/fmip_teccl/README.md)。

## 验证原始模型适配器

适配器测试逐行比较原始模型的变量和约束。优化后的 AllGather 已消去部分辅助变量，因此这里需要指定优化前冻结的 SCIP 模型。在项目根目录打开 WSL，使用已安装 MILP Lab 依赖的 Python 运行以下命令。

```bash
cd claude-milp-lab
export TECCL_SOURCE="$(cd ../TE-CCL-main/tmp/exact_perf_baseline && pwd)"
python -B -m unittest discover -s tests -p test_teccl_adapter.py
```

优化后的模型另用 `TE-CCL-main/test_exact_formulation.py` 检查最优值、原模型可行性和热启动。该脚本从 `TE-CCL-main/` 运行，会写入 `results/exact_perf/regression.json`。
