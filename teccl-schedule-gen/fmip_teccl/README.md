# FMIP 在 TE-CCL AllGather 上的适配实验

[结果与适用范围](RESULTS.md) · [逐例数据](outputs/cases.csv) · [训练记录](outputs/training.json) · [核验统计](outputs/audit.json)

## 方法来源

使用 [ICLR 2026 论文](https://arxiv.org/pdf/2507.23390) 第 4 节的离散流匹配与推理引导方法，并使用附录 E.2 的 Predict-and-Search。作者给出的[代码](https://github.com/Lhongpei/FMIP/tree/38744b33dc1f2254c5e012eb6596ba56eb310d7a)放在相邻的 `fmip_ref`。直接导入官方的 `DiscreteFlow` 和 `InferenceScheduler`，使用官方的加噪、速率矩阵、无引导转移与余弦时间表。[引导推理](bench.py)对照[官方实现](https://github.com/Lhongpei/FMIP/blob/38744b33dc1f2254c5e012eb6596ba56eb310d7a/fmip/pl_gmip_model.py#L252-L285)编写。每步从整数分布抽取 10 个候选，按标准化违反代价的负值计算 softmax 权重，温度 1。用它们加权转移速率，最后用大于 0.5 的概率预测 1。

论文覆盖连续和离散变量。此处的静态 GPU 直连 AllGather 在固定时域下可写成纯二元可行性问题，使用作者支持的 only_discrete 路径，没有需要预测的连续变量。论文表 7 采用 12 层、64 维、300 轮。本实验使用本地实现的 3 轮双向消息传递、32 维 GNN，训练 40 轮，推理 12 步。下游使用本地 SCIP。这里只能评价这个 CPU 适配版，不能据此推断原论文在其他任务的速度。

## 模型与约束

[图构造与网络](core.py)按照给定候选时域 H 创建变量 x(s,i,j,c,t)，表示源卡 s 的第 c 块在 t 时隙从 i 发往 j。剔除发往源卡、早于最短传播时间的发送和到达晚于 H 的发送。一次预测整个时域。等价消去缓冲区和需求变量，因为每个非本地需求只收到一次，任意时刻的持块状态都等于此前已到达的该块发送量。

- 每个非本地需求的全部到达变量之和等于 1。
- 每条链路每个发送时隙发送量不超过容量。
- 对于每次非源卡转发，该变量不得超过开始发送前已到达的该块数量之和。到达时刻包含链路时延。结束时刻取最后一次到达，保留末尾等待时隙。

这三类约束与变量构成带符号系数的二部图。输入包含时隙、传播时延、容量、最早可发送时间、接收负载、当前噪声变量和流时间等。训练使用专家完整解和二分类交叉熵。时域内目标为零，最短总时隙由外层从理论下界递增搜索。引导代价为 50 倍的约束违反平方和，等式用双侧残差，不等式只惩罚正向违反。标准化后该统一倍数基本抵消。

[下游求解](bench.py)沿用[官方 Predict-and-Search 的排序方式](https://github.com/Lhongpei/FMIP/blob/38744b33dc1f2254c5e012eb6596ba56eb310d7a/downstream/gurobi_predsearch.py#L73-L116)。预测本身已可行则直接返回。否则对概率最低的 30% 和最高的 3% 变量分别倾向于 0 和 1，允许这两组中合计最多 10% 与偏好不同，数量向下取整。二元变量上的绝对偏差可直接写成 x 或 1−x。用这个额外约束建立 SCIP 子问题。受限子问题无解时允许进入下一时域，不据此声明原问题无解。没有额外调用不受限的求解器兜底。

## 可复现性

项目根目录为 `D:\teccl\teccl-schedule-gen`，依赖已有 WSL、PyTorch、SciPy、PySCIPOpt、TE-CCL 与 Gen 的训练权重及原始样本。若已存在对应的 `fmip_ref`，跳过下载。

```powershell
git clone https://github.com/Lhongpei/FMIP.git fmip_ref
git -C fmip_ref checkout 38744b33dc1f2254c5e012eb6596ba56eb310d7a
```

在新的实验副本内使用空的 `fmip_teccl/outputs` 运行以下命令。保留 `value/outputs`，用于加载 Gen 的价值网络、核对原有动作与最优性证明。若只需要核验已有结果，可单独运行最后两条命令。训练会重写同名权重，基准会跳过配置一致且已完成的记录。

```powershell
.\fmip_teccl\run.ps1 train
.\fmip_teccl\run.ps1 bench
.\fmip_teccl\run.ps1 report
.\fmip_teccl\run.ps1 audit
```

- [训练](train.py)使用原有 200 + 400 张训练图和 40 张验证图。每图 1 条 SCIP 专家完整排程。AdamW 初始学习率 0.0015，余弦衰减，批大小 12，按验证集固定噪声下的最低交叉熵选权重。Gen 沿用此前权重，其额外的价值网络训练还用过同一批图的 1,200 条自生成轨迹。
- [评测](bench.py)对所有方法使用同一输入配置。FMIP、紧凑 SCIP 均从理论下界起最多尝试 3 个相邻时域，SCIP 每个时域给 3 秒求解时间，超时且无解时停止。Gen 使用此前的单步起排加宽度 2 的价值搜索，不使用保护模式。模型没有接收参考答案。按拓扑指纹检查数据划分。只用已存的最短时隙数打分。
- CPU 预热后以单线程轮换顺序测 3 次，取每实例中位数。包括构图、建模、网络推理、搜索、求解和提取排程。不计加载、训练和统一事后校验。逐例加速比按共同成功实例逐一相除再取中位数。原始数据存于 `outputs/verified`。JSON 的 times 是三次总时间，meta 中分段时间来自首次运行。早期试跑的 `outputs/cases` 不参与任何统计。
- [独立核验](audit.py)对每份成功排程做逐块检查、仿真回放和原始 TE-CCL 的 SCIP checkSol，并确认紧凑矩阵往返转换不丢失动作或等待时隙。复用[原始最短时隙证据](../value/outputs/audit.json)评估最优率。另按相同随机流复现裸 FMIP 输出，在最短时域统计各类冲突，参考时域只用于此次事后诊断。
