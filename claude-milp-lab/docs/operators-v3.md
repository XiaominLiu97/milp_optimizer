# TE-CCL 结构算子团队 v3

[实时看板](../operators-dashboard.html) · [本轮双实验快照](../runs/operators/20261214-105446-b9d279/dashboard.html) · [初筛与泛化](../runs/operators/20261214-105446-b9d279/report.md) · [投影复评](../runs/operators/20261214-105446-b9d279/projection/report.md)

## 可以直接使用的入口

在项目目录打开 PowerShell 7。沿用已有 Claude Code、DPAPI 网关和 Ubuntu-22.04 中的 `.venv-linux`。设计阶段使用 API，数值测试与新实例求解在本机执行。

```powershell
./run-operator-team.ps1
./run-operator-solver.ps1 -InputFile examples/joint-new.json
```

第一条命令创建全新的设计和两轮实验。加 `-SkipProjection` 可以仅跑第一轮。若先单独运行了 `./design-operators.ps1`，可用 `./run-operator-team.ps1 -DesignId <设计编号>` 消费一次审查通过的未使用设计。测量按场景和种子串行执行，每组内部打乱顺序。实时页从 runs/operators/latest.js 读取本机快照，独立快照可离线打开。

第二条命令从已通过完整性和效果审计的版本中选取冻结策略。当前默认保留 v2。每个新输入仅做特征计算、单次路由、一次 SCIP optimize 和原问题校验。禁止把未达标的研究包作为默认版本。若要复核本次研究包，可以显式指定以下参数。

```powershell
$id = '20261214-105446-b9d279'
./run-operator-solver.ps1 -RunId $id -EvaluateOnly -InputFile examples/joint-new.json
./run-operator-solver.ps1 -RunId $id -EvaluateOnly -Projection -InputFile examples/joint-mesh.json
```

第一条研究调用执行自适应策略。本次没有区域满足准入条件，因此它会保留 v2。第二条研究调用在支持范围内使用第二轮冻结的纯投影。强制开算子的结果保存在第一轮报告的 forced 组。两次研究调用都不改变默认版本。

## 主 Agent、专家与执行边界

[团队定义](../teams/operators-v3.json) 由 [调度器](../milp_lab/operator_team.py) 通过已有网关启动独立 Claude Code CLI 会话。采用主 Agent 分工、最多三个专家并发、审查和本地数值裁决的结构，参考 [Anthropic 多 Agent 实践](https://www.anthropic.com/research/multi-agent-research-system)。本轮 7 个角色共调用 8 次，传播专家遭遇一次上游 504，自动重试成功。未使用原生 Agent Teams 调度器。

主 Agent 提出数学假设与联合组合。五名专家在 [算子语言](../milp_lab/operator_dsl.py) 中选择动作、组合特征、生成数值表达式。审查 Agent 决定是否可进入实验。解析器只接受有界算术语法，禁止任意代码执行。实际选择和评分见 [程序](../runs/operators/20261214-105446-b9d279/programs.json)。[求解器代码](../milp_lab/teccl_plugins.py) 实现以下数学规则、回调时机、资源上限、错误记录与硬性可行性检查。当前自主生成的范围是动作组合与评分逻辑，提出全新证明规则或更改 SCIP 源码仍需开发者实现和校验。

| 回调 | 数学依据与约束 | 本轮初筛行为 |
|---|---|---|
| [Presolver](https://www.scipopt.org/doc/html/PRESOL.php) | 放松竞争容量，按有效 α、传输时隙数和交换机瞬时转发求最早到达。只固定严格早于该界的流、缓冲和需求变量，排除交换机源。 | 固定 31,746 次 |
| [Propagator](https://www.scipopt.org/doc/html/PROP.php) | 需求单调，前时隙为 1 可向后推 1，后时隙为 0 可向前推 0。发送流受本地 GPU 缓冲上界约束。只处理活跃变量。 | 148,265 次调用，686 次收界，含大量跳过 |
| [Separator](https://pyscipopt.readthedocs.io/en/latest/tutorials/separator.html) | 相同源、块和 GPU 链路的有效到达至多一次，发送端缓冲不减，故截至 t 的该链路发送前缀和至多为发送端在 t 的缓冲值。仅加被 LP 违反的有效割。 | 提交 104 条，未统计 SCIP 最终留用数 |
| [Primal Heuristic](https://pyscipopt.readthedocs.io/en/latest/tutorials/heuristic.html) | 依据剩余目的地、扇出、链路延迟和窗口配额构造 GPU 中继日程。只提交完整解，通过 checkSol 后才 trySol。经过交换机才能到达时可能构造失败。 | 接受 14 个解 |
| [Branching Rule](https://pyscipopt.readthedocs.io/en/latest/tutorials/branchrule.html) | 只在 SCIP 当前允许的最高优先级分数候选中，按分数性、伪成本、锁和剩余时隙排序，保留完整分支。 | 初筛 0 次，未获得性能证据 |

主 Agent 选了 presol + prop。四个训练场景分别交叉原始与已优化 MILP、空白对照、五个单项、主组合及全组合。所有组使用相同的 v2 后端参数，关闭热启动。初筛代价采用平移几何平均，未解决任务按两倍时限加准备时间计。优化模型的无插件对照为 0.397，传播器为 0.403。入围需要至少一个场景中组合内所有回调都产生实际动作，因此 0.403 是有效插件候选中的最佳值。回退策略会再次和 v2 对照。

[单独的分支覆盖检查](../runs/operators/20261214-105446-b9d279/branch-diagnostic.json) 在 3×3 Mesh、1 块、10 时隙下关闭两组的对称处理、预求解、分离与启发式，得到相同最优值 −52,400。自定义分支执行 2,517 次，占用 2,600 个搜索节点，原生为 575。探索阶段另有诊断用例达到 5 秒时限。全部诊断均排除在正式实验之外。

## 第一轮的样本和判定

按 [TE-CCL](https://doi.org/10.1145/3651890.3672249) 的时间扩展流建模，在当前仓库的一次求解 AllGather、PAPER 目标上测试。优化模型沿用 v2 的最大值投影等已验证变换。以首轮 47 个输入中的 4 个训练样例初筛，再对 24 个训练输入、6 个验证输入、14 个新配置、3 个 DGX2 留出输入配对测量。训练拓扑为 Mesh、DGX1 和 NDv2。时延覆盖 11–942 μs，带宽倍率 0.42–1.87，块数 1–5。β 取各实际链路吞吐量的倒数，单位为 μs/块。带宽倍率、块大小与时隙长度共同决定离散容量。

训练使用种子 61 和 73，验证、测试使用 83 和 97。两个相邻训练样例都要匹配语义、离散边结构和 v2 策略，四次运行都同质量最优、实际生效、无回调错误，最小速度比 ≥1.02× 且几何平均 ≥1.10× 才允许局部启用。选择策略、训练前缀、输入和代码摘要在验证前冻结。验证还要求至少命中一个新算子、整体 ≥1.03×。验证与两个测试集都要求完整证明且每例 ≥0.80×。验证未达标时继续输出诊断，禁止据此重新选择同轮候选。

346 次测量中有 322 次最优、24 次证明不可行。强制启用优化 MILP 与传播器的速度比分别为训练 0.915×、验证 0.952×、新配置 0.881×、DGX2 0.982×。17 个留出场景中 2 个较快，均为 NDv2。自适应启用次数为零。各组速度比为 v2 中位耗时除以实验中位耗时，再对完整同质量场景取几何平均。求解耗时包含建模与原始校验，排除进程启动和离线训练。不同参数同时变化，分组不足以做单因素因果推断。

## 第二轮的等价投影

[投影建模](../milp_lab/arrival_projection.py) 仅支持无交换机、无自环、无对称约束、不要求提前一时隙、PAPER 目标的 AllGather。每个非本地目标的每块必须恰好到达一次。到达时刻 a 等于发送时隙加有效链路延迟，取值 1 到 H。消去需求与缓冲变量后，以 −100(H−a+1) 作为该流的目标系数，保留原始滑动窗口容量约束。前缀发送量至多等于相应时刻的累计接收量。该不等式由唯一接收和发送前持有推出，反向又能推出每次发送前持有。按累计到达恢复缓冲和需求、补零并重建最大值辅助变量，最后校验原问题。

独立使用 8 个 Mesh 训练、4 个验证、6 个新配置和 4 个 DGX1 测试输入。DGX1 仅在第二轮训练中留出。两种子配对，训练冻结后同时报告纯投影和额外启用调度启发式的结果。每个验证或测试集合都要求 ≥1.05×，最差单例 ≥0.80×，完整证明且回调无异常。纯投影入选后未过门槛。132 次测量全最优。每组 44 次运行，纯投影累计变量从 177,972 降至 80,460，约束从 215,240 降至 74,968，但 SCIP 总耗时从 5.60 秒升至 14.07 秒。可优先研究按需添加前缀行以及基于变量变界事件的增量推理，另开新留出集验证。

## 核验

在项目根目录使用现有 WSL Python 环境运行以下命令。报告重建会重新核对冻结摘要、配对和证明状态，不重新训练。浏览器交互逻辑另用 Node 检查。

```bash
.venv-linux/bin/python -m unittest tests.test_teccl_plugins tests.test_operator_study tests.test_joint tests.test_scip_selector
.venv-linux/bin/python -m milp_lab.projection_report runs/operators/20261214-105446-b9d279/projection
node tests/test_operator_dashboard.cjs
```
