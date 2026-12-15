# 从 MILP 完整排程学习下一步决策

截至 2026 年 12 月 14 日，已有论文用 MILP 离线生成整天的排程，再把每个时段的状态和动作拆开训练。在线运行时，模型只给当前时段的动作，系统执行后更新状态，再调用模型。下面的能源调度论文使用数值状态，未使用视觉或语言输入。

## 直接对应的两篇论文

**1. 最适合照着实现的监督学习例子。** Dinh 和 Kim 的 [MILP-Based Imitation Learning for HVAC Control](https://arxiv.org/abs/2012.00286) 在[预印本第 6 页算法 1](https://arxiv.org/pdf/2012.00286#page=6) 给出了完整循环。

- 第 6–15 行对每个历史日求一次 MILP，得到 24 个小时的功率和室温。逐小时取室内外温度、电价和时刻作为输入，用该小时的最优功率作标签。
- 第 17 行用这些样本监督训练深度神经网络。第 19–31 行每次只预测一个功率值，执行一小时，更新温度后再决策。

**2. 用完整解构造专家轨迹。** Huy 等的 [Robust real-time energy management for a hydrogen refueling station using generative adversarial imitation learning](https://doi.org/10.1016/j.apenergy.2024.123847)（Applied Energy，2024）与上述方法的区别在训练方式。

- [第 3.2.1 节](https://trhbhuy.github.io/publication/2024-apen/2024-apen.pdf#page=7) 对每个场景求解覆盖整个周期的确定性 MILP。每个解拆成 T 个状态与动作对，N 个场景共 NT 对。生成对抗模仿学习（GAIL）用这些样本训练判别器，由判别器提供奖励来训练策略。
- [式 (23)–(24)](https://trhbhuy.github.io/publication/2024-apen/2024-apen.pdf#page=6) 和[第 3.2.3 节](https://trhbhuy.github.io/publication/2024-apen/2024-apen.pdf#page=8) 明确了在线粒度。每小时读取时刻、电价、光伏出力、需求和上一时段储氢状态，输出该小时的三个流量，再更新储氢状态。仿真中每个周期为 24 小时。**一步可以同时包含多个设备的动作。**

## 离散派工与约束处理

**如何只选下一道工序？** Ingimundardottir 和 Runarsson 的 [Discovering dispatching rules from data using imitation learning](https://doi.org/10.1007/s10951-017-0534-0)（Journal of Scheduling，2018）用 Gurobi 求最优解。在已有部分排程下，作者用 MIP 评估选择不同工件后可达到的最短完工时间，学习候选项之间的偏好。推理时给候选工件打分，只派发最高分工件的一道工序。这个方法需要反复求解剩余问题来标注候选项，实验以逐步构造出的完整排程评价效果。[作者全文，式 (8)、第 4 节、第 6.1 节式 (17)](https://www.researchgate.net/publication/317972636_Discovering_dispatching_rules_from_data_using_imitation_learning_A_case_study_for_the_job-shop_problem)

**如何处理不可行动作？** Sun 等的 [Imitation learning-based online optimal scheduling for microgrids](https://ietresearch.onlinelibrary.wiley.com/doi/10.1049/rpg2.12909) 在式 (19)–(20) 中用当前观测和上一时段电池状态预测当期储能动作及风、光功率。模型为 XGBoost。作者在式 (23)–(24) 附近说明如何依据动作概率与容量边界修正输出，避免直接执行违反约束的预测。

**如何在模仿后进一步优化？** Zhao 等的 [Hierarchical Reinforcement Learning for Integrated Energy System Scheduling Based on Large Language Model Forecasting](https://www.mdpi.com/1996-1073/19/17/4044)（Energies，2026）第 3.2.3 节式 (40)–(44) 依次给出了全时域 MILP、逐步样本、行为克隆损失、当前动作和约束修正。作者用行为克隆初始化两层策略，再用 PPO 优化。这里大语言模型承担预测任务，调度由策略网络完成。

## 机器人和集合通信里有多接近的工作？

- Jawale 等的 [ScheduleGen](https://arxiv.org/pdf/2610.39429#page=7)（2026，预印本）对多机械臂技能做 MILP 时序协调，提取联合轨迹并通过仿真回放生成示范，供模仿学习使用。要留意[附录 D 表 5](https://arxiv.org/pdf/2610.39429#page=22) 中 YAM 视觉运动策略的具体设置。它输入三路 RGB 和机器人状态，语言自注意力关闭，一次预测 50 步动作。它支持用优化器合成机器人示范的想法，无法作为视觉语言模型严格单步输出的证据。
- Zheng 等的 [SmartCCL](https://doi.org/10.1109/SECON68281.2026.11579060)（2026）研究 AllGather 转发决策。[可查摘要](https://eurekamag.com/research/108/536/108536577.php)介绍了多智能体深度强化学习与集中式贪心修正，拿 MILP 解作性能对照。仅凭摘要无法确认其是否使用 MILP 轨迹做监督，也无法确认它在实际通信中每个时隙调用一次模型。

## 读论文时要分清的两种轨迹

在 HVAC 和加氢站的例子中，轨迹来自最终排程，时间索引对应任务执行过程。如果收集分支定界树中的节点、候选变量和分支选择，训练出的策略会决定求解器下一步对哪个变量分支。后者可对照 Gasse 等的 [Exact Combinatorial Optimization with Graph Convolutional Neural Networks](https://papers.neurips.cc/paper_files/paper/2019/hash/d14c2267d848abeb81fd590f371d39bd-Abstract.html)，两类训练标签不能直接互换。

## 将思路用于 TE-CCL AllGather

下面是按本仓库数据做的回放与实验建议。现有的 [AllGather 求解代码](TE-CCL-main/teccl/solvers/allgather.py#L660) 返回五元组 `(s, i, j, c, k)`，表示第 k 个时隙从节点 i 向节点 j 发送源节点 s 的第 c 块数据。按 k 分组，保留同一时隙的所有并发发送。若时隙只等待在途传输，也应保留空动作。

以 [4 卡 Mesh 排程](TE-CCL-main/results/mesh_allgather/schedule.json) 为例，每卡初始持有自己的一个块。按发送端在发送前必须已持有数据的条件回放，得到以下两条样本。

| 时隙 | 决策时可见的状态 | 当期动作标签 |
|---|---|---|
| 0 | 各 GPU 只有自己的块 | 启动 10 次并行传输 |
| 1 | GPU 0 缺源 3 的块，GPU 3 缺源 0 的块，GPU 1、2 已收齐 | GPU 1 将源 3 的块发给 GPU 0，同时将源 0 的块发给 GPU 3 |

两步后四张卡都收齐了四个块。这里的第二步只在遵循第一步示范后成立。若线上第一步改了发送方案，应从真实到达状态重新决策，照搬原来的第二步可能无效。

1. **只用在线可用的输入。** 编码拓扑、持有的块、在途传输、剩余链路容量和未满足需求。训练时按延迟更新到达状态，避免把未来的完成时间和路径喂给模型。有交换机时需要额外处理转发与复制语义，仓库的 [GPU 回放器](TE-CCL-main/verify_scip.py#L45) 只适用于无交换机拓扑。
2. **输出可并发的集合。** 可先用图神经网络给候选发送打分，屏蔽不合法的发送，再按照链路共享容量筛选当期动作。训练时避免把同一时隙中记录的先后顺序当作优先级。
3. **纠正策略走偏后的状态。** 先做行为克隆，再对模型在仿真中实际到过的状态，固定已执行动作和在途流，离线求剩余问题并补充当前时隙标签。这一做法借鉴 [DAgger](https://proceedings.mlr.press/v15/ross11a.html)。
4. **用完整执行效果评估。** 按拓扑或实例划分训练集和测试集，统计完成率、约束违规率、相对 MILP 参考解的完工时间差距、每步决策与下发延迟。等价的最优排程可能很多。若目标是实时执行，还应比较推理与下发耗时相对时隙的占比。若目标是加速离线排程合成，则比较整个生成过程耗时。
