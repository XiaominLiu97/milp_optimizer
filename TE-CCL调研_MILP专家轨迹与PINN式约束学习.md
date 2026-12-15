# TE-CCL 集合通信调度调研｜MILP 专家轨迹与 PINN 式约束学习

整理于 2026 年 12 月 14 日 · 研究对象为 AllGather 的离线排程合成与在线逐时隙决策

**如果部署时只想让模型给出下一步，优先用 MILP 排程训练逐时隙策略。** 把一个时隙内可以并发的发送看成一个动作集合。执行后，模型根据实际到达的数据重新决策。PINN 的思路可以补充训练信号，让模型在没有专家标签的实例上也能利用容量、时序和需求约束。

| 对照项 | 路线 A · 模仿 MILP 专家轨迹 | 路线 B · PINN 式约束学习 |
|---|---|---|
| 主要问题 | 当前应该发哪些块？ | 在给定时隙数内，怎样满足排程约束？ |
| 训练信号 | 从完整排程回放得到的状态与动作 | 从数学模型计算的约束残差与优化目标 |
| 是否需要专家解 | 行为克隆需要示范，需标明解的质量 | 可无标签训练，需有可计算的约束 |
| 典型输出 | 当前时隙的并行发送集合 | 给定时间窗口内的候选解，或供单步策略训练的约束损失 |
| 主要风险 | 早期决策偏离示范，后续遇到陌生状态 | 连续解取整后违约，局部可行却无法按时收齐 |
| 如何验证 | 让模型独立执行到结束，测完工时间与决策开销 | 对整数解检查原始约束，必要时用 SCIP 修复或证明 |

**阅读建议**　想看如何拆分排程，先读 [Dinh 和 Kim 的算法 1](https://arxiv.org/pdf/2012.00286#page=6)。想研究无标签求解，先读 [PI-GNN](https://arxiv.org/abs/2107.01188) 和 [L2O-MINLP](https://arxiv.org/abs/2410.11061)。第 3 节用本仓库的 4 卡样例说明两条路线如何结合，第 4 节列出验证方案。文献结果、样例回放和待验证的设计分别标注。

## 1. 从 MILP 完整排程学习下一步决策

给定实例，混合整数线性规划（MILP）求出覆盖 $T$ 个时隙的排程。按实际执行顺序回放，记录每次发送**之前**的状态 $s_t$ 与专家动作集合 $A_t^*$。离线训练可以看见整段示范，部署时策略只接收当前可用信息。

$$
\mathcal D = \{(s_t,A_t^*)\}_{t=0}^{T-1},\qquad
\widehat A_t = \pi_\theta(s_t),\qquad
s_{t+1}=\mathrm{Step}(s_t,\widehat A_t).
$$

如果专家求解时知道未来的带宽变化，而策略看不到这些信息，相同的当前状态可能对应不同的专家动作。需要在测试中分别报告固定带宽和动态带宽下的结果。

### 直接对应的两篇论文

**1. 监督学习生成单步决策。** Dinh 和 Kim 的 [MILP-Based Imitation Learning for HVAC Control](https://arxiv.org/abs/2012.00286) （IEEE Internet of Things Journal，2022）在[预印本第 6 页算法 1](https://arxiv.org/pdf/2012.00286#page=6) 给出了完整循环。

- 第 6–15 行对每个历史日求一次 MILP，得到 24 个小时的功率和室温。逐小时取室内外温度、电价和时刻作为输入，用该小时的最优功率作标签。
- 第 17 行用这些样本监督训练深度神经网络。第 19–31 行每次只预测一个功率值，执行一小时，更新温度后再决策。

**2. 用完整解构造专家轨迹。** Huy 等的 [Robust real-time energy management for a hydrogen refueling station using generative adversarial imitation learning](https://doi.org/10.1016/j.apenergy.2024.123847)（Applied Energy，2024）与上述方法的区别在训练方式。

- [第 3.2.1 节](https://trhbhuy.github.io/publication/2024-apen/2024-apen.pdf#page=7) 对每个场景求解覆盖整个周期的确定性 MILP。每个解拆成 T 个状态与动作对，N 个场景共 NT 对。生成对抗模仿学习（GAIL）用这些样本训练判别器，由判别器提供奖励来训练策略。
- [式 (23)–(24)](https://trhbhuy.github.io/publication/2024-apen/2024-apen.pdf#page=6) 和[第 3.2.3 节](https://trhbhuy.github.io/publication/2024-apen/2024-apen.pdf#page=8) 明确了在线粒度。每小时读取时刻、电价、光伏出力、需求和上一时段储氢状态，输出该小时的三个流量，再更新储氢状态。仿真中每个周期为 24 小时。**一步可以同时包含多个设备的动作。**

### 离散派工与约束处理

**如何只选下一道工序？** Ingimundardottir 和 Runarsson 的 [Discovering dispatching rules from data using imitation learning](https://doi.org/10.1007/s10951-017-0534-0)（Journal of Scheduling，2018）用 Gurobi 求最优解。在已有部分排程下，作者用 MIP 评估选择不同工件后可达到的最短完工时间，学习候选项之间的偏好。推理时给候选工件打分，只派发最高分工件的一道工序。这个方法需要反复求解剩余问题来标注候选项，实验以逐步构造出的完整排程评价效果。[作者全文，式 (8)、第 4 节、第 6.1 节式 (17)](https://www.researchgate.net/publication/317972636_Discovering_dispatching_rules_from_data_using_imitation_learning_A_case_study_for_the_job-shop_problem)

**如何处理不可行动作？** Sun 等的 [Imitation learning-based online optimal scheduling for microgrids](https://ietresearch.onlinelibrary.wiley.com/doi/10.1049/rpg2.12909) 在式 (19)–(20) 中用当前观测和上一时段电池状态预测当期储能动作及风、光功率。模型为 XGBoost。作者在式 (23)–(24) 附近说明如何依据动作概率与容量边界修正输出，避免直接执行违反约束的预测。

**如何在模仿后进一步优化？** Zhao 等的 [Hierarchical Reinforcement Learning for Integrated Energy System Scheduling Based on Large Language Model Forecasting](https://www.mdpi.com/1996-1073/19/17/4044)（Energies，2026）第 3.2.3 节式 (40)–(44) 依次给出了全时域 MILP、逐步样本、行为克隆损失、当前动作和约束修正。作者用行为克隆初始化两层策略，再用 PPO 优化。这里大语言模型承担预测任务，调度由策略网络完成。

### 机器人和集合通信里有多接近的工作？

- Jawale 等的 [ScheduleGen](https://arxiv.org/pdf/2610.39429#page=7)（2026，预印本）对多机械臂技能做 MILP 时序协调，提取联合轨迹并通过仿真回放生成示范，供模仿学习使用。要留意[附录 D 表 5](https://arxiv.org/pdf/2610.39429#page=22) 中 YAM 视觉运动策略的具体设置。它输入三路 RGB 和机器人状态，语言自注意力关闭，一次预测 50 步动作。该实验展示了如何用优化器合成机器人示范。它未验证带语言输入且严格单步输出的 VLA（视觉语言动作模型）。
- Zheng 等的 [SmartCCL](https://doi.org/10.1109/SECON68281.2026.11579060)（2026）研究 AllGather 转发决策。[可查摘要](https://eurekamag.com/research/108/536/108536577.php)介绍了多智能体深度强化学习与集中式贪心修正，拿 MILP 解作性能对照。仅凭摘要无法确认其是否使用 MILP 轨迹做监督，也无法确认它在实际通信中每个时隙调用一次模型。

### 读论文时要分清的两种轨迹

在 HVAC 和加氢站的例子中，轨迹来自最终排程，时间索引对应任务执行过程。如果收集分支定界树中的节点、候选变量和分支选择，训练出的策略会决定求解器下一步对哪个变量分支。后者可对照 Gasse 等的 [Exact Combinatorial Optimization with Graph Convolutional Neural Networks](https://papers.neurips.cc/paper_files/paper/2019/hash/d14c2267d848abeb81fd590f371d39bd-Abstract.html)，两类训练标签不能直接互换。

## 2. 借鉴 PINN，用约束残差训练 MILP 候选解

### 从微分方程到优化问题

物理信息神经网络（PINN）可以直接用方程和初始条件构造损失。例如求解 $u'(t)+ku(t)=0$、$u(0)=u_0$，可在采样时刻 $t_j$ 计算

$$
L_{\mathrm{ODE}}=\frac{1}{N}\sum_{j=1}^{N}
\left|u_\theta'(t_j)+ku_\theta(t_j)\right|^2
+\lambda_0\left|u_\theta(0)-u_0\right|^2.
$$

把这一思路迁移到 MILP 时，训练信号来自优化模型本身。下文用“PINN 式”描述这种类比。相关论文通常使用自监督优化、物理启发图神经网络、可微整数规划等名称。

考虑最小化 $c^\top x$，约束为 $Ax\le b$、$Ex=d$、$\ell\le x\le u$，并要求 $i\in I$ 时 $x_i$ 为整数。假设网络输出层已处理变量上下界，可尝试下面的惩罚损失。这里 $[z]_+=\max(z,0)$ 按元素计算。

$$
\begin{aligned}
L_{\mathrm{MILP}}={}&c^\top x_\theta
+\lambda_1\|[Ax_\theta-b]_+\|_2^2\\
&+\lambda_2\|Ex_\theta-d\|_2^2
+\lambda_3\sum_{i\in I}\sin^2(\pi x_{\theta,i}).
\end{aligned}
$$

这是一个实验起点。前三项分别衡量目标值、不等式超限与等式残差，最后一项鼓励整数取值。若输出层没有处理边界，还需补充边界约束。各项应按量纲和约束数量归一化，有限权重下的低损失仍可能包含违规。

### 如何处理整数变量

| 方法 | 数学原理 | 特点 |
|---|---|---|
| 正弦惩罚 | $\sin^2(\pi x)$ | 适用于一般整数变量，局部极小值较多 |
| 二次惩罚 | $x(1-x)$ | 适用于 $[0,1]$ 内的二元变量 |
| Sigmoid 退火 | $\sigma(z/\tau)$ | 逐渐降低温度，使输出趋近 0 或 1 |
| Gumbel-Softmax | 可微离散采样 | 支持随机探索 |
| STE | 前向取整，反向使用近似梯度 | 实现简单，梯度有偏 |
| 可学习取整 | 神经网络决定向上或向下取整 | 能学习变量之间的关联 |
| Feasibility Projection | 投影或迭代修复 | 改善约束可行性 |

对于 $x\in[0,1]$ 的二元变量，$x(1-x)$ 在两个端点为零，在 $0.5$ 处最大。它可以鼓励离散化，但无法保证多个变量联合取整后仍然可行。

例如要求 $x_1+x_2+x_3=1$ 且三个变量均为二元。连续输出 $(0.34,0.33,0.33)$ 的等式残差为零，逐项四舍五入却得到 $(0,0,0)$。这种互斥选择可以用分组选择一个候选项来实现。若多个选择还竞争同一条链路，就需要联合检查容量。

### 五篇相关工作与代码

| 论文 | 如何获得训练或优化信号 | 对 TE-CCL 的启发与限制 |
|---|---|---|
| Tang 等，[Learning to Optimize for Mixed-Integer Non-linear Programming with Feasibility Guarantees](https://arxiv.org/abs/2410.11061) | 面向参数化 MINLP，使用整数修正层与梯度投影 | 适合结构重复、参数变化的实例。投影的理论结论有前提，需核对离散时序和等式约束是否满足这些条件 |
| Schuetz 等，[Combinatorial Optimization with Physics-Inspired Graph Neural Networks](https://arxiv.org/abs/2107.01188) | 将组合问题写成能量函数，用 GNN 优化松弛后的能量 | 可对单个实例直接优化。原文主要面向 QUBO 等问题，一般 MILP 还需编码约束和连续变量 |
| Cacciola 等，[The Differentiable Feasibility Pump](https://arxiv.org/abs/2411.03535) | 从梯度优化角度解释和扩展可行性泵 | 可研究如何在松弛与取整间寻找可行解，关注找到首个整数可行解的时间 |
| Demelas 等，[Predicting Accurate Lagrangian Multipliers for Mixed Integer Linear Programs](https://arxiv.org/abs/2310.14659) | 预测拉格朗日乘子，直接优化松弛给出的界 | 最小化问题中可辅助改善下界。乘子本身不能直接作为可执行排程 |
| Nair 等，[Solving Mixed Integer Programs Using Neural Networks](https://arxiv.org/abs/2012.13349) | Neural Diving 预测部分整数变量，求解器补全剩余变量 | 可作为神经网络与 SCIP 协作的对照。该方法使用求解数据，和纯无标签残差训练有区别 |

**代码入口**　[L2O-MINLP 研究代码](https://github.com/pnnl/L2O-MINLP) 与 [REINS 软件包](https://github.com/LucasBoTang/REINS) 可用来对照参数化实例的整数修正和可行性处理。若只求一个实例，可把网络参数作为优化变量现场训练，同时与直接优化连续松弛决策变量的方案比较。两种方案都要计入每个实例的优化时间。

### 可行性和最优性如何区分

- **候选解可行**要求将最终离散动作代回原始约束，按相同的容差和时间语义验证。训练损失只能衡量近似程度。
- **证明最优**还需要排除更好的排程。最小化问题中的可行解提供上界，有效松弛可以提供下界。没有有效下界时，只能报告相对参考解的差距。
- **证明不可行**需要独立证据。网络没有找到解、求解器超时或搜索停滞，都只能记为尚未确定。

## 3. 两条路线怎样用于同一个 AllGather 实例

### 仓库样例回放

现有的 [AllGather 求解代码](TE-CCL-main/teccl/solvers/allgather.py#L660) 返回五元组 `(s, i, j, c, k)`，表示第 k 个时隙从节点 i 向节点 j 发送源节点 s 的第 c 块数据。按 k 分组，保留同一时隙的所有并发发送。若时隙只等待在途传输，也应保留空动作。

以 [4 卡 Mesh 排程](TE-CCL-main/results/mesh_allgather/schedule.json) 为例，每卡初始持有自己的一个块。按发送端在发送前必须已持有数据的条件回放，得到以下两条样本。

| 时隙 | 决策时可见的状态 | 当期动作标签 |
|---|---|---|
| 0 | 各 GPU 只有自己的块 | 启动 10 次并行传输 |
| 1 | GPU 0 缺源 3 的块，GPU 3 缺源 0 的块，GPU 1、2 已收齐 | GPU 1 将源 3 的块发给 GPU 0，同时将源 0 的块发给 GPU 3 |

两步后四张卡都收齐了四个块。第二步的前提是 GPU 1 已经收到源 0 和源 3 的数据。若线上第一步改了发送方案，应从真实到达状态重新决策，照搬原来的第二步可能无效。

**用路线 A 看这个样本**，策略在时隙 1 的监督标签是 GPU 1 的两次并行发送。**用路线 B 看同一个状态**，GPU 2 也持有源 0 和源 3 的块。若它到目标节点的链路存在且容量、时延都允许，经 GPU 2 转发也可能按时完成。因此要允许满足所有约束的等价方案，并用最终完工时间检验质量。

### 固定时隙数的可行性实验

在 [AllGather 变量定义](TE-CCL-main/teccl/solvers/allgather.py#L57) 中，`flow` 表示是否启动传输，`buffer` 表示时隙开始时是否持有块，`total_demand_sat` 表示相应需求是否已满足。[目的端约束](TE-CCL-main/teccl/solvers/allgather.py#L78)区分了普通时隙和最后一个时隙。回放时应当区分发送、在途和到达三个阶段。

固定时隙宽度和通信语义，给定 $K$ 个时隙，尝试用时空图神经网络生成候选排程。可以先去掉时间目标，仅优化可行性。

$$
L_K=\lambda_c L_{\mathrm{capacity}}
+\lambda_a L_{\mathrm{causality}}
+\lambda_b L_{\mathrm{buffer}}
+\lambda_d L_{\mathrm{demand}}
+\lambda_i L_{\mathrm{binary}}.
$$

| 损失项 | 对应检查 |
|---|---|
| 容量 | 所有共享同一链路的发送，加上此前已占用的容量，能否同时容纳 |
| 因果 | 发送端在发送时是否已持有数据，是否满足传播与传输延迟 |
| 缓存 | 预测的块持有状态是否与此前持有、实际到达和交换机规则一致 |
| 需求 | 在第 $K$ 个时隙结束时，每个目的节点是否收齐要求的数据 |
| 二元性 | 需要离散的变量是否接近 0 或 1，取整后能否通过原始约束检查 |

找到通过验证的排程后，可以尝试更小的 $K$。若要声称 $K$ 最短，还需排除所有更小的可行时隙数。只有在可行性随时隙数单调、允许补空闲时隙时，证明 $K-1$ 不可行才足以排除所有更短排程。

### 联合训练与在线执行建议

下面是拟在 TE-CCL 验证的方案，尚无该组合的训练实测结果。用图神经网络或 Graph Transformer 编码当前状态，给候选的链路与数据块组合打分。训练时同时使用专家示范、当前时隙的违规惩罚和跨时隙的完成情况。

$$
L_{\mathrm{train}}=
L_{\mathrm{BC}}+\alpha L_{\mathrm{step}}+\beta L_{\mathrm{rollout}}.
$$

行为克隆项 $L_{\mathrm{BC}}$ 只用于有标签的状态。$L_{\mathrm{step}}$ 衡量候选动作的容量超限、数据未到即发送等局部问题。$L_{\mathrm{rollout}}$ 衡量连续执行后还剩多少未满足需求。训练中若要通过多步回放反向传播，需要可微近似，使用离散模拟器时可改用策略梯度。部署时每次只生成当前动作集合。

1. **只用在线可用的输入。** 编码拓扑、持有的块、在途传输、剩余链路容量和未满足需求。训练时按延迟更新到达状态，避免把未来的完成时间和路径喂给模型。有交换机时需要额外处理转发与复制语义，仓库的 [GPU 回放器](TE-CCL-main/verify_scip.py#L45) 只适用于无交换机拓扑。
2. **输出可并发的集合。** 可先用图神经网络给候选发送打分，屏蔽不合法的发送，再按照链路共享容量筛选当期动作。训练时避免把同一时隙中记录的先后顺序当作优先级。
3. **纠正策略走偏后的状态。** 先做行为克隆，再对模型在仿真中实际到过的状态，固定已执行动作和在途流，离线求剩余问题并补充当前时隙标签。这一做法借鉴 [DAgger](https://proceedings.mlr.press/v15/ross11a.html)。

## 4. 如何验证两条路线各自的收益

| 实验组 | 方法 | 重点回答的问题 |
|---|---|---|
| 参考组 | 原始 TE-CCL + SCIP，另设简单贪心策略 | 给定时间预算能得到多好的排程，快速规则能达到什么水平？ |
| A | 专家轨迹行为克隆 + 可行性检查 | 只靠示范能否独立完成整段通信？ |
| B | 固定 $K$ 的约束损失 + 取整和修复 | 无标签时能否找到可行解，修复开销有多大？ |
| A+B | 行为克隆 + 约束损失，沿用 A 的执行检查 | 在相同示范数量和推理预算下，违规与超时能否减少？ |
| 混合求解 | 多个候选排程经验证或修复后作为 SCIP 初始解 | 能否缩短首次找到可行解的时间和达到目标最优性间隙的时间？ |

**数据划分**　按完整实例或拓扑划分训练和测试，避免同一排程的相邻时隙跨集合。先在 4 卡 Mesh 验证回放，再测试含交换机的原始 NDv2 配置。按[本仓库复现说明](TE-CCL-main/README_SCIP.md)保留节点 0 的交换机语义，排除已作废的 16 GPU 对照结果。

**评价指标**　统一时间预算，分别报告修复前后的约束违规率、整段完成率、完工时间、相对 MILP 参考解的差距，以及未能完成的实例数。参考解尚未证明最优时，不能把这个差距称为最优性间隙。

**部署开销**　离线排程合成统计完整的候选生成、修复与求解时间。在线策略统计每时隙状态采集、推理、约束检查和下发延迟的中位数与 P99，和时隙宽度比较。排程文件中的模拟时间与真实 GPU 通信耗时应分开报告。

**建议顺序**　先跑参考组和 A，确认策略可独立完成通信，再对照 A+B 判断约束训练是否带来收益。若标注成本过高，优先验证 B。若必须证明最优性，保留 SCIP 完整搜索，将神经网络用于生成初始候选解。
