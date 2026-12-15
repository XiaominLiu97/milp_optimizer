# TE-CCL V5 固定 MILP 后端实验

## 用途

本轮回答一个问题：相同离散网络、相同 MILP 和相同 SCIP 参数下，新增回调能否缩短证明时间？

固定基线来自 `runs/evolution/20261214-111524-43ad8e/bundle` 的 compact_inventory.py。每个样本使用冻结的特征选择器确定该样本的设置，所有配对共享设置。没有使用 V4 的自动算子路由。保持全局精确搜索、单线程和零 gap，关闭热启动。每份 incumbent 还原并用原模型验证。最优值或已证明状态不一致时中止。每个阶段在同个种子和实例内打乱顺序并串行执行。

## 运行

在项目根目录使用已配置的 WSL Ubuntu-22.04、PySCIPOpt 和 Claude Code。网关仍由 run-gateway.ps1 从本机已有配置启动。数据已经存在时，第一组命令会跳过完成的样本。

```powershell
wsl.exe -d Ubuntu-22.04 --cd /mnt/d/teccl/claude-milp-lab -- .venv-linux/bin/python -m milp_lab.hard_pool runs/hard-pools/20261214-v5
wsl.exe -d Ubuntu-22.04 --cd /mnt/d/teccl/claude-milp-lab -- .venv-linux/bin/python -m milp_lab.hard_pool runs/hard-pools/20261214-v5 --deep
wsl.exe -d Ubuntu-22.04 --cd /mnt/d/teccl/claude-milp-lab -- .venv-linux/bin/python -m milp_lab.hard_pool runs/hard-pools/20261214-v5 --extra
.\run-backend-team.ps1 -Step full
```

使用 `-Step design` 仅运行首轮设计。使用 `-ParentTrial <实验ID>` 恢复未审计实验，保留原始调用和已有计时。已审计实验不会再次运行。浏览器打开 backend-dashboard.html 查看当前实验。实验目录下的 dashboard.html 为静态快照。

## 难例和数据隔离

从固定基线的 90 个配置和 15 个补充异构配置筛选。时限 1.15 秒，复筛使用 6 秒，种子 997。入选要求至少 300 次 LP 迭代或复筛进入多个节点。仅在预处理超时不作为进入搜索树的证据。按每条链路的时延时隙、窗口长度和整数容量，结合交换节点、时隙总数和 chunk 数去重。指纹不处理节点置换同构。

配置重复编号 3、4 分给测试。编号 1 中的模板 00、01、02、06、09、15 留作验证。其余用于训练。分组只检验已见网络家族上的未见配置。预筛用过留出集的基线难度，未用任何算子效果。不同难例的预算为 1.65、2.8 或 6 秒，保存在 protocol.json。每个测试配置完整评估八组方案，第二种子只复测冻结候选和基线。

## 自主设计与边界

主 Agent 解读训练信号，三位专家生成 Python 数值算法，独立复核员检查推理。第一代专家并行提出独立假设，第二代使用主 Agent 的反馈与上一代源码。生成程序可以构造数据结构和控制流，不能访问求解器对象。宿主管理数学约束和实际写操作。第二代拒绝完全相同的抽象语法树，具体变化应结合看板源码判断。

* 事件传播订阅变换后活跃变量的上下界收紧事件。固定同一来源、chunk 和有向边。非源发送端在 t 时尚未收到则前缀发送为零，接收端对同一 chunk 至多接收一次，因此该前缀的发送和不超过发送端在 t 的库存。只监控部分有效前缀。每次从 SCIP 重读局部界，独立验证反值会使最小左端超过右端。
* 时空分离仅适用于纯 GPU 网络。对同一来源与 chunk 选择目的 d 和截止 D，令源阈值为 −1，目的阈值为 D。Agent 从正 LP 支持选择中间阈值。宿主重建所有满足 send > Tᵤ 且 arrival ≤ Tᵥ 的跨界变量，包括 LP 为零的变量。其和至少为 B(d,D)。从目的库存回溯到来源必存在路径，沿路径首次进入前缀区域只能经过传输，因为等待沿时间正向移动。只有当前 LP 违反、通过有效性检查且未重复的行才提交。阈值构造由 Agent 决定，代码不声称精确最小割。
* 分支只从 SCIP 的最高优先级分数整数流变量中选择。输入含候选负载、容量、时延、伪成本和剩余时隙。统计负载只覆盖符合条件的分数流。SCIP 保留两侧搜索。动作数为零时无法从时间噪声判断算子收益。

## 归因

奖励为各配对基线成本除以候选成本的几何平均。证明完成使用包含构模、插件加载、求解和原模型复核的耗时，未证明使用两倍 SCIP 时限加准备时间。超时的 gap 和上下界保存在 measurements.jsonl。双方都证明完成的加速单列。以相同配对比较组合与其中最佳单算子、相对各单项乘积的交互比、移除某一项后的边际比。三项交互比包含两两作用。

训练先选三例做两代全因子。第二代只接收第一代这三例的训练反馈。其余训练实例比较每代提名的候选和基线。先排除错误，优先有动作和较少的证明损失，再按奖励排序。冻结候选后不根据留出结果重选。部署门槛为验证与合并测试奖励均大于 1.05、没有新增证明损失、至少一次动作且没有回调异常。按实例聚类重采样区间用于描述不确定性。小样本的区间和部署门槛不能替代多机器验证。

## 离线求解和复核

解压 offline-solver.zip，进入目录，安装 engine/requirements.txt 对应依赖。执行下列命令。可用未见参数 JSON 替换示例。输入需属于单次 PAPER AllGather 域，保留默认交换机语义，不启用对称性或减少时隙选项。默认 auto 使用审核后的策略。fixed 关闭定制算子。experimental 仅用于显式复测冻结挑战者。

```sh
python solve.py --input example.json --output output.json --time-limit 30 --mode auto
```

在原工作区的 WSL 虚拟环境执行以下命令可重算证据和统计。需保留基线和实验目录。审计不会重新计时或访问 API。

```sh
.venv-linux/bin/python -m milp_lab.hard_report runs/hard-backend/<实验ID>
.venv-linux/bin/python -m milp_lab.check_hard_release runs/hard-backend/<实验ID>
.venv-linux/bin/python -m unittest discover -s tests -p test_hard_backend.py
node tests/test_hard_dashboard.cjs
```

check_hard_release 会额外解压离线包并用示例输入分别测试默认和实验路由。分支专项诊断在完成测试后执行，复用基线复筛种子 997，使用 8 秒预算，在出现过多节点的配置上比较无插件与两代分支规则，单独保存在 branch-probe.jsonl。专项诊断混合训练与测试实例，不能用于估计泛化收益。
