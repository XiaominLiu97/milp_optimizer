# TE-CCL 优化实验

[开发迭代与实验效果](DEVELOPMENT.md) 记录每轮改了什么、相对谁比较、是否保留，以及未达标的原因。以下四个目录分别收录代码入口、对照表和原始证据。

| 方向 | 解决的问题与代码 | 分类结果 | 关键观察 |
| --- | --- | --- | --- |
| 01 · TE-CCL | [原始模型](https://github.com/XiaominLiu97/milp_optimizer/tree/778e5b2557739263a6b11f251162501775c7d4df) 与 [SCIP 求解器](https://github.com/XiaominLiu97/milp_optimizer/tree/teccl-scip) | [模型与回归](results/01-teccl/README.md) · [三种子计时](results/01-teccl/ndv2.csv) | NDv2 保持 10 个时隙，端到端耗时中位数从 31.588 降至 4.227 秒 |
| 02 · Agent Team | [离线团队](claude-milp-lab/) 多轮设计与验证建模、参数和算子 | [逐轮报告](results/02-agent-team/README.md) · [审计表](results/02-agent-team/trials.csv) | v2 和 v4 延迟加载复核通过，v7 联合组未超过固定基线 |
| 03 · ScheduleGen | [逐时隙决策](teccl-schedule-gen/) 生成满足容量与接收约束的动作 | [版本与规模](results/03-schedulegen/README.md) · [逐例对照](results/03-schedulegen/decisions.csv) | 4–9 卡主测中单步起排加价值搜索 96/96 最短。大规模多块仍受时间和内存限制 |
| 04 · FMIP | [轻量版](teccl-schedule-gen/fmip_teccl/) 与 [论文配置](teccl-schedule-gen/fmip_paper/) 预测全时域变量 | [两版对照](results/04-fmip/README.md) · [配对计时](results/04-fmip/comparison.csv) | 论文配置裸预测 76/96 最短，接入 SCIP 后 95/96 最短 |

TE-CCL 提供模型和约束校验。Agent Team 改进求解流程。ScheduleGen 与 FMIP 共用数据和评测接口，分别预测一个时隙和整个时域。后两条路线中的时隙数衡量排程质量，CPU 毫秒数衡量生成排程的开销。这里没有实测 GPU 通信吞吐。

[技术路线图](MILP_技术路线_2026-12-09/MILP_加速技术路线_单页.pptx) · [专家轨迹与约束学习](TE-CCL调研_MILP专家轨迹与PINN式约束学习.md) · [团队演化调研](EAT-source-research.md) · [一步决策调研](MILP一步决策文献调研.md) · [新实验记录方法](DEVELOPMENT.md#update)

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
