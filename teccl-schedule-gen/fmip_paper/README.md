# FMIP 官方网络在 TE-CCL 上的训练与对照

本目录独立于轻量版实验。模型在本地从随机初始化训练，使用作者的 [MILPGCN](https://github.com/Lhongpei/FMIP/blob/38744b33dc1f2254c5e012eb6596ba56eb310d7a/fmip/models/gnn.py)、[离散流和时间表](https://github.com/Lhongpei/FMIP/blob/38744b33dc1f2254c5e012eb6596ba56eb310d7a/fmip/utils/flow_scheduler.py)和[学习率调度](https://github.com/Lhongpei/FMIP/blob/38744b33dc1f2254c5e012eb6596ba56eb310d7a/fmip/utils/lr_schedulers.py)。作者代码版本为 38744b33dc1f2254c5e012eb6596ba56eb310d7a。本实验没有载入其他问题的模型。原作未要求先在通用 MILP 上做额外预训练。

## 如何对照论文

| 项目 | 本次配置 |
|---|---|
| 网络 | 官方 MILPGCN 的 only_discrete 分支，12 层，64 隐藏维度，二分类 |
| 输入 | 二元变量的下界、上界、目标系数、上下界存在标志、当前噪声值。约束节点只输入右端项，边为原始带符号系数。等式展开成两条不等式 |
| 训练 | 600 张图，316,951 个二元标签，300 轮，批量 8，随机种子 42，AdamW，初始学习率 0.0002，权重衰减 0.0001，每步余弦衰减 |
| 损失 | [论文公式 4](https://arxiv.org/pdf/2507.23390) 的离散交叉熵项。训练时对每张图独立抽取时间，再对每个变量按 1−t 的概率替换成均匀二元噪声 |
| 验证 | 每 5 轮在 40 例验证集做一次无引导的 12 步采样。沿用作者二元分类指标，按批次算平均精度 AP，按图数加权。选验证 AP 最高的权重。逐轮记录的交叉熵只用于诊断 |
| 引导 | 余弦时间表 12 步，每步抽 10 份解，用 50 倍正残差平方和标准化后计算负能量权重。温度从 0.1、1、10 中按验证集可行数、平均违反量、平均精度依次选择 |
| 求解 | Predict-and-Search 加 SCIP，另测不加预测限制的紧凑 SCIP，Gen 使用已训练的单步动作模型与价值网络、宽度 2、分支 4，无质量保护 |

[原论文表 7](https://arxiv.org/pdf/2507.23390)与个别官方任务脚本的训练损失和推理步数不同，本次优先采用论文的交叉熵和 12 步。CPU 训练关闭消息层仅用于节省内存的反向重算，参数仍参加反向传播。[一致性测试](test.py)对两张验证图的批量前向输出与官方公开入口做逐值对照，同时检查等式展开和下游求解。

## 保持一致的部分和实验限制

- 使用和 Gen 相同的 600 张训练图、40 张验证图和 96 例评测配置，按指纹隔离。专家为本地 TE-CCL 加 SCIP 的最短排程。Gen 的价值网络另外使用训练图上的自生成轨迹。没有使用测试集选择权重或温度。
- 固定时域的 TE-CCL 直连 AllGather 中，缓冲状态和需求状态可以通过已有流量推导。复用[紧凑矩阵](../fmip_teccl/core.py)的发送变量和三类约束，未给官方网络附加定制特征。没有连续变量，固定时域目标为零，外层从理论下界试到下界加 2。求解时看不到参考最优值。流采样只引导可行性。
- 本机使用 CPU，原论文使用 H100。后端为 SCIP，原论文使用 Gurobi。gurobipy 仅用于兼容官方模块导入。本任务没有原论文专用的下游参数，沿用先前对照中的 30% 低分变量、3% 高分变量和 10% 允许偏差。限制邻域无解不证明原问题无解。SCIP 每个时域限时 3 秒，求解超时且无解时停止。达到预算仍无可行排程按失败统计。
- 热身后用单线程轮换顺序测试，每个实例每种方法运行 3 次。原始 FMIP 的结果是同一批预测直接二值化后的诊断值。它与 FMIP 加 SCIP 共享相同的构图与网络调用，按各自实际尝试的时域累计耗时。组合方案完成后额外进行的裸模型诊断不计入组合耗时。每例按耗时中位数选一次记录，保留各次的时隙数。训练、权重加载与统一事后验证均不计时。
- 校验包括独立逐块检查、仿真回放、原始 TE-CCL 的 SCIP checkSol 及紧凑表示的往返测试。最优性复用[已核验的最短时隙记录](../value/outputs/audit.json)。最短时域和求解耗时是两个不同指标。

## 运行

在项目根目录的 PowerShell 操作。依赖既有 WSL、Torch 2.6.0 CPU、SciPy、SCIP、TE-CCL 和相邻的 fmip_ref 官方仓库。新增依赖装在本目录 .deps，包括 torch-geometric 2.6.1、pandas 2.2.3、gurobipy 12.0.3。按次序运行下列命令即可完整复现，训练和验证也可在独立进程中并行执行。训练从已有 resume.pt 接续，独立重训请使用新的实验副本和空 outputs。

```powershell
.\fmip_paper\run.ps1 train
.\fmip_paper\run.ps1 test
.\fmip_paper\run.ps1 select
.\fmip_paper\run.ps1 pipeline
```

[训练进度](outputs/training.json) · [选模记录](outputs/selection.json)。全部结束后由 pipeline 生成 RESULTS.md、outputs/cases.csv、outputs/summary.json、outputs/audit.json 及 outputs/verified 逐例记录。用于测试的是 outputs/selected.pt，不是按训练过程中验证交叉熵暂存的 model.pt。

## 单步生成完整排程

在 [采样函数](sample.py) 中传入 `steps=1`，生成时间从 0 直接到 1。图中有多少个候选发送变量，就返回多少个取 1 的概率。默认配置仍为 12 步。下面的例子使用现有权重、网络对象 `net` 和给定的通信时域 `h`。

```python
from fmip_paper.model import Batch, Graph, OUT, load
from fmip_paper.sample import sample

model = load(OUT / "selected.pt")
g = Graph(net, h)
p = sample(model, Batch([g]), steps=1)
y = (p > 0.5).astype(int)
plan = g.decode(y) if g.feasible(y) else None
```

传入 `temperature=0.1` 可启用约束引导。单步引导只调用一次网络，再抽取 10 份候选解，按违反约束的程度加权。若返回的二值解不可行，不能据此推断时域无解。

用 `.\fmip_paper\run.ps1 one_step` 运行[对照评测](one_step.py)。三组都只尝试理论下界，固定种子 42，不接 SCIP，不扩大时域。12 步组优先复用权重、配置和实例一致的已有首轮预测。结果保存到 [one_step.json](outputs/one_step.json)。其中 `direct` 为单步无引导，`guided` 为单步有引导，`guided12` 为 12 步有引导的可行性。对单步解，`missing` 和 `duplicate` 分别表示遗漏和重复的接收需求数，`other` 表示违反的容量与转发约束条数。


## 本次训练的运行记录

原训练进程在完成第 40 轮后被 WSL 的内存限制终止。恢复时读取第 40 轮的模型、AdamW 状态、余弦调度器和随机状态。第 41 轮起，上限为每个计算子批约 25,000 条边，单张图不拆分。每批依旧先为 8 张图产生完整噪声，再按整个批的变量数归一化累积梯度并仅更新一次。另限制 CPU 内存分配器的缓存。共保存了第 1 至 300 轮的连续记录。现在的训练脚本默认从第一轮就启用内存控制，重新训练时因浮点累加顺序可能出现数值差异。
