# TE-CCL V2 · 联合动作流匹配

[离线对比报告](outputs_full/report.html) · [汇总指标](outputs_full/comparison.json) · [逐例排程](outputs_full/cases.jsonl) · [最终权重](outputs_full/selected.pt) · [五种推理种子](outputs_full/seeds.json)

## 实测结论

在原有的 96 个 AllGather 实例上，完全直接输出的模型经常违反并发约束。冲突重采样能提高可行率，但无法保证完成或最优。当前模型不适合单独替代 MILP。

| 方法 | 可行 / 全部 | 最短 / 全部 | 成功生成完整排程的耗时中位数 |
|---|---:|---:|---:|
| 直接 TE-CCL + SCIP | 87/96 (90.63%) | 87/96 (90.63%) | 57.70 ms |
| raw · 每时隙一次联合生成 | 43/96 (44.79%) | 41/96 (42.71%) | 7.03 ms |
| resample · 冲突组重采样 | 86/96 (89.58%) | 64/96 (66.67%) | 14.62 ms |

各行成功实例不同。只对双方均生成完整排程的实例计算逐例加速中位数，raw 为 2.05 倍（43 例），resample 为 2.99 倍（80 例）。同一组 80 例上，MILP、resample 的耗时中位数分别为 45.24 和 12.91 ms。加速比先逐例相除再取中位数。CPU 计时从内存中的拓扑规格开始，包含建模或状态编码、动作生成、解码、冲突重采样和状态更新，排除训练、权重加载、文件读写和事后核验。模型用相同噪声重复三遍取中位数，MILP 每例测一次。这里衡量排程计算耗时，未测真实 GPU 通信。

| 数据集 | MILP 可行 / 最短 | raw 可行 / 最短 | resample 可行 / 最短 |
|---|---:|---:|---:|
| 4–7 卡独立测试 60 例 | 60 / 60 | 40 / 38 | 60 / 53 |
| Mesh、DGX1 4 例 | 4 / 4 | 3 / 3 | 4 / 3 |
| 8–9 卡非对称压力 32 例 | 23 / 23 | 0 / 0 | 22 / 8 |

最短指满足所有需求的最少通信时隙。使用第一版已独立证明的参考时隙，包括 3 条达到理论下界且经 SCIP 核验的压力集排程。直接 MILP 逐个时域求可行解，每个时域限制 3 秒，关闭提前到达的次级目标。9 例求解超时计作本次没有返回可行解。所有测试图本身都有可行解。模型的 53 条原始失败均为动作冲突，重采样的 10 条失败均为超过时隙预算，保留已执行前缀。所有成功的模型主评测排程经模拟回放和 TE-CCL 原始约束检查，没有优化修复。

主评测每例从种子 42 开始。固定权重，分别用种子 42–46 运行 96 例，raw 平均可行率 46.25%、最优率 42.29%，resample 为 90.21%、65.00%。未做多次采样择优。五种种子用于检查推理稳定性，不代表五次独立训练。

## 模型和决策边界

借鉴 [ScheduleGen 第 4 节](https://arxiv.org/pdf/2610.39429#page=7) 的优化示范与仿真回放，以及[附录 D](https://arxiv.org/pdf/2610.39429#page=22) 的 DiT 流匹配策略。采用 VLA 风格的状态编码器和联合动作头，任务固定为 AllGather，输入为结构化图状态，没有视觉、文本或语言模型。一次预测 1 个通信时隙。未复现机器人图像编码器和 50 步动作块。

- [data.py](data.py) 根据时隙开始时的缓存、在途和缺失状态构造节点与块张量。只编码发送者已持有、目标未收到且不在途、存在直连边的位置。该掩码排除单个非法动作，不能保证多个动作联合合法。不使用后续专家动作和最优时域作为输入。
- [model.py](model.py) 使用图注意力、两层 4 头 DiT、48 维隐状态和时间条件调制。所有合法位置共同参与自注意力。输出是 [源 GPU, 当前发送 GPU, 接收 GPU, 块号] 对应的稀疏二元张量。95,617 个可训练参数，没有 v1 的 27 维手工特征。
- [train.py](train.py) 从高斯噪声到正负 1 联合动作做直线路径流匹配。最终模型预测二元端点概率，再由端点计算速度。损失包括二元交叉熵、截断时间权重的速度误差、同链路及同接收需求的发送总数误差与超限惩罚。使用 Beta(1.5,1) 时间采样，18% 的样本将时间设为 0。四步 Euler 积分后一次性用零阈值解码。没有动作排名、贪心选边、最大匹配或求解器代选。
- [infer.py](infer.py) 的 raw 每个有候选动作的时隙只采样一次，若联合冲突，整例判失败。resample 检查链路容量和重复接收，因为跨接收端没有共享约束，所以保留合法的接收端动作组，对冲突组采用同一时隙状态下第一组通过检查的联合样本。每批再抽 4 个，最多含首次共 33 个。无合法样本就报告失败，不填充动作。两种模式均允许等待，执行时隙上限为 4 倍拓扑下界加 2 倍最大延迟。仅适用于静态直连、整数容量和整时隙到达的 AllGather。
- [benchmark.py](benchmark.py) 调用第一版 compare_direct.direct 作为直接 MILP 基线。模型仅依赖 simulator.Network 和 State 的物理规则，独立推理不加载 SCIP。单元测试会让原贪心函数一经调用就报错。

## 实验和复现

训练沿用 200 条原始示范，新增 400 条训练实例。新样本含 4–7 卡、每卡 1–3 块以及部分不对称链路。与验证、测试、基准和压力集按带权拓扑指纹隔离。20 个未决实例单独存档。合计 3,194 个有候选动作的时隙、53,534 个二元位置。outputs 保存初始速度预测模型，outputs_endpoint 保存 200 条示范的端点模型，outputs_full 保存 600 条示范的最终模型。最终训练 70 轮，4 CPU 线程，训练循环约 74 秒。根据 40 例验证集优先比较重采样可行数、最优数，再看原始最优数、可行数，选择第 60 轮。测试集不参与选模。

当前机器使用 WSL Ubuntu-22.04、Python 3.10、PyTorch 2.6.0+cpu、NumPy 2.2.6、PySCIPOpt 6.3.0。同级目录 TE-CCL-main 提供本地 SCIP 分支。PowerShell 启动脚本从 v2/.deps 加载 PyTorch，从 ../wsl-packages 加载 NumPy 与 SCIP。首次从 Windows 挂载目录加载 PyTorch 可能较慢。

```powershell
Set-Location D:\teccl\teccl-schedule-gen
.\v2\run.ps1 test
.\v2\run.ps1 infer --spec example.json --mode raw
.\v2\run.ps1 infer --spec example.json --mode resample --out demo_v2.json
```

复用已验证的原始和新增训练集，在新目录中复现训练、选模和评测。若要重新生成新增训练集，先执行 `.\v2\run.ps1 augment --out v2/extra_new`，并相应替换下文的 --extra 路径。生成与训练要求新目录，选模、计时、种子评测和报告会更新指定目录的对应文件。

```powershell
.\v2\run.ps1 train --endpoint --extra v2/extra --epochs 70 --out v2/outputs_new
.\v2\run.ps1 select --out v2/outputs_new
.\v2\run.ps1 benchmark --out v2/outputs_new --seconds 3 --seed 42 --repeats 3
.\v2\run.ps1 seeds --out v2/outputs_new
.\v2\run.ps1 report --out v2/outputs_new
```

所有脚本也可在项目根目录用 `python3 -m v2.模块名` 执行。Linux 环境安装 requirements.txt 中的 NumPy 和 PySCIPOpt，再用 `python3 -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.6.0+cpu` 安装 CPU 版 PyTorch，并将同级 TE-CCL-main 加入 PYTHONPATH。
