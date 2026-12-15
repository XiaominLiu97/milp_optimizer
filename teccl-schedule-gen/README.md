# TE-CCL ScheduleGen

用 TE-CCL 的 AllGather MILP 产生完整示范，训练在每个通信时隙选择并发发送集合的策略。运行推理时只需要 NumPy 和模型权重。原 TE-CCL 源码和旧实验保留在同级目录。

[离线实验报告](runs/report.html) · [评测汇总](runs/results.json) · [原始约束检查](runs/verified.json) · [五卡样例输出](runs/example_schedule.json)

### 模型与直接求解 MILP 的速度比较

查看[同目标计时结果](runs/direct_comparison.json)。运行 `.\run.ps1 compare_direct --seconds 3` 可复测。此处让 SCIP 从理论下界逐个时域求可行解，找到最短排程即停止，省去 PAPER 次级目标。计时从读入内存的拓扑规格到完整排程，包括建模或特征计算、推理和解码，排除模型加载、训练、磁盘读写和事后复核。每例 MILP 计时一次，模型固定种子重复五次取中位数。脚本比对每条模型排程与原始评测文件是否一致。

matched_median_ms 只对本次直接 MILP 成功的实例分别取耗时中位数。paired_median_speedup 对每个成功实例先求 MILP 耗时与模型耗时之比，再取中位数。超时实例的真实求解时间未知，不计入加速比。最优时隙沿用完整评测中已验证的参考值。离线报告对应上一次评测，计时不含模型侧的拓扑初始化，原来的专家耗时还包含次级目标与部分重试。比较速度请用本次同目标计时结果。

## 本次实验

在 WSL Ubuntu-22.04、Python 3.10、NumPy 2.2.6 与 PySCIPOpt 6.3.0 上运行。训练及主评测种子为 42。训练集 200 个实例，验证集 40 个，独立测试集 60 个。各组拓扑不重叠。另有 4 个原生拓扑基准和 32 个非对称压力实例。两份权重在压力测试前已冻结。

下表每格为「最短时隙命中数 / 例数 · 平均相对差距」。差距先逐例计算实际时隙除以最短时隙再减 1，最后取算术均值。所有方法在全部实例上都完成了需求。

| 策略 | 独立测试 | Mesh、DGX1 | 压力测试 |
|---|---:|---:|---:|
| 短延迟优先 | 52/60 · 4.42% | 3/4 · 8.33% | 14/32 · 14.93% |
| 稀缺优先 | 60/60 · 0% | 4/4 · 0% | 27/32 · 3.68% |
| 行为克隆 BC | 59/60 · 0.56% | 4/4 · 0% | 30/32 · 1.30% |
| 流匹配 Flow | 59/60 · 0.56% | 4/4 · 0% | 31/32 · 0.24% |

- **常规集上，简单规则已有竞争力。** 稀缺优先先处理当前可用发送方少的需求，再偏好低延迟和较少副本。它在 60 例中全部达到最短，计算也更快。模型在非对称压力集上更有优势。
- **流匹配存在采样波动。** 同一份权重用推理种子 42–46 独立跑五遍，测试集差距平均 1.08%（0%–2.36%），压力集平均 0.76%（0.24%–1.30%）。这里只改变推理噪声，未重复随机初始化训练。每个集合开始时重置随机数流，单独运行某条图时噪声可能与批量评测不同。
- **可行性和最优性分开检查。** 两个模型的 192 条主评测轨迹都通过了独立回放和 TE-CCL 原始约束检查。可行性由动作筛选、冲突处理与状态更新共同保障。没有调用优化器修复模型排程。达到最短时隙的实例数衡量调度质量。
- **耗时有取舍。** 压力集完整排程的 CPU 耗时中位数为稀缺优先 0.94 ms、BC 2.10 ms、Flow 7.98 ms。包括特征计算、解码与模拟更新，不含加载权重、读写文件与事后校验。这里只做仿真，无法据此推断实机加速或满足具体链路的在线决策时间预算。
- **失败样例。** 报告压力集第 24 例有 9 卡，每卡 3 块，最短 13 个时隙。BC 用 13，Flow 用 14，稀缺优先用 18，短延迟优先用 21。可在报告里展开各时隙检查最后一批到达。独立测试的两个模型各有一例从 3 个时隙增加到 4 个，最差相对差距为 33.33%。

## 直接使用

在当前机器的 PowerShell 中运行以下命令。脚本通过 WSL 使用同级的 `../wsl-packages` 和 `../TE-CCL-main`。如果使用 Linux，可将这两个目录加入 PYTHONPATH，设置 OPENBLAS_NUM_THREADS=1，把每条命令的 `.\run.ps1 任务名` 改为 `python3 任务名.py`。依赖版本见 requirements.txt。生成数据、运行完整测试与原始约束验证依赖本地带 scip_backend 的 TE-CCL 分支。

```powershell
Set-Location D:\teccl\teccl-schedule-gen
.\run.ps1 predict --spec example.json --model runs/flow.npz --seed 42 --out demo.json
.\run.ps1 predict --spec example.json --model runs/bc.npz
.\run.ps1 test
```

在 [example.json](example.json) 中，nodes 为 GPU 数量，chunks 为每个源节点的块数，links 每行是 [发送节点, 接收节点, 每时隙可发块数, 到达需要的时隙数]。每一行表示单向链路，反向需单列。图须强连通。epoch_seconds 用于将时隙换算为仿真通信时间。每个时隙返回若干 [源节点 s, 发送节点 i, 接收节点 j, 块号 c]，下标从 0 开始。空列表表示等待。示例运行结果为 4 个时隙，模拟通信时间 2.5 ms。predict 的 verified 字段表示模拟器回放通过。

如需在每个时隙重新决策，可调用下列接口。对接外部环境时，必须把实际已知的到达状态同步到 state.eta，不能把尚未发出的块标作已到达。

```python
import json
from pathlib import Path
from simulator import Network, State, project
from policy import Policy

net = Network(json.loads(Path("example.json").read_text()))
policy = Policy.load("runs/flow.npz", seed=42)
state = State(net)
while not state.done:
    candidates = state.candidates()
    actions = project(net, candidates, policy(state, candidates)) if len(candidates) else []
    state.step(actions)
```

## 复现实验

输出到全新目录，保留已交付的数据、权重和报告。generate、train 和 stress 要求输出目录不存在。若只想重新训练，可跳过生成步骤，直接使用已给出的 data 和 stress32。evaluate、verify 和 report 会更新指定 run 目录中的对应评测文件。

```powershell
.\run.ps1 generate --counts 200 40 60 --seed 42 --seconds 3 --out data_new
.\run.ps1 train --data data_new --out runs_new --epochs 40 --kind both --seed 42
.\run.ps1 stress --count 32 --seed 2026 --seconds 2 --out stress_new
.\run.ps1 evaluate --data data_new --run runs_new --stress stress_new --seed 42 --repeats 5
.\run.ps1 verify --run runs_new
.\run.ps1 report --data data_new --run runs_new --stress stress_new
```

只做基础评测时可跳过 stress，evaluate 省略 --stress。生成期间的 Status-3 表示当前时域不可行，Status-9 表示当前子问题达到了时间限制。每次求解都保留状态。时间上限和机器负载可能导致重跑时专家路径或通过数量发生变化，优先用保存的 JSONL 复现模型。

## 从 ScheduleGen 到集合通信

[ScheduleGen 第 4 节](https://arxiv.org/pdf/2610.39429#page=7) 用联合调度构造示范，回放筛选后做模仿学习。[附录 D](https://arxiv.org/pdf/2610.39429#page=22) 列出机器人视觉流匹配和状态行为克隆的配置。此处沿用示范生成、联合决策、回放与独立闭环评测的思路。将机械臂轨迹换为数据块传输，视觉策略换为共享候选动作网络。每次输出一个时隙，未复现原文的视觉编码器、50 步动作序列与大型 DiT。

1. **数据生成**　[generate.py](generate.py) 直接构建本地 AllGatherFormulation。主样本使用 4–7 卡、每卡 1 或 2 块、每条边每时隙容量 1 或 2、到达耗时 1 或 2 个时隙的随机双向图。用带容量和时延的颜色细化指纹去重，忽略节点编号与块数。原生 Mesh 使用源码 side_length=2 的连接定义，DGX1 为 8 卡。均用每块 0.0625 GB、慢链路时隙。各拓扑原生基准每卡 1 块和 2 块的最短时间分别是 2 和 3 个时隙。
2. **最短时隙**　从最短路直径与每个接收节点的累计入链路容量下界开始，用可行贪心排程提供上界。逐个时域检查，只有前面的时域都证明不可行且当前解通过 SCIP 原始约束检查和独立回放时，才认定最短。固定时域内优先用 PAPER 目标促使数据更早到达。基础的 304 条示范均求得该次级目标的最优解。记录中 makespan_optimal 与 paper_optimal 分开保存。
3. **压力集**　[stress.py](stress.py) 另外生成 8–9 卡、每卡 2 或 3 块的有向图。首轮无解时切换为仅求可行性，超时后允许用达到理论下界且通过 SCIP 原始约束的排程证明最短。最终 stress32 的 32 例中，15 例达到 PAPER 最优，8 例在时限内取得可行解，6 例经可行性重试取得解，3 例由下界与可行排程共同证明。只比较完工时隙。stress_data、stress_full 和 stress_final 保留早期尝试记录，不属于额外样本。未决实例写入 rejected.jsonl，最终两套数据的该文件均为空。
4. **回放**　[simulator.py](simulator.py) 保存每个节点对每个块已知的到达时刻。每步先收齐到期块，再生成合法候选，排除未持有、已收到或在途的块。按模型分数排序后，遵守链路容量和同一接收方同一块只安排一次的限制。允许同一源块复制到多个节点。当前解码会尽可能选满合法动作，不能主动把可发的所有动作延后。这一限制也适用于两种贪心策略。
5. **训练**　[policy.py](policy.py) 按轨迹回放产生 1,051 个时隙、14,474 个候选与 7,918 次正标签。27 个特征包括链路容量、时延、竞争关系、剩余接收量、最短路与潜在下游覆盖。仅训练集拟合标准化参数。两个网络均为 64、32 单元的两层 ReLU MLP，NumPy 实现 Adam，学习率 0.002，批量 256。[train.py](train.py) 每 5 轮及首末轮进行验证集完整回放，按平均完工差距选模，同分选验证损失更低者。BC 选第 25 轮，Flow 选第 30 轮。
6. **流匹配**　BC 用二元交叉熵直接打分。Flow 将示范动作集合编码为 ±1 向量，从高斯噪声沿直线插值，采样 t ~ Beta(1.5, 1)，学习目标动作与初始噪声之差。每个候选同时读取自身噪声状态、时间、同链路与同一接收需求下竞争动作的状态和。推理用 4 步 Euler 积分、8 组联合采样的均分排序。两种损失量纲不同，只在各自训练曲线内比较。
7. **验证**　[evaluate.py](evaluate.py) 不读取专家下一步动作做决策，按每一步预测更新状态。[verify.py](verify.py) 将完整排程对应的 flow、buffer、total_demand 变量直接赋值给 TE-CCL，调用 SCIP checkSol 检查原始约束。检查对象是主种子的排程。其他推理种子均经模拟回放。7 项自动测试含转发时序、容量、重复接收、原模型求解、梯度数值检查和权重重载。

## 适用边界

仅支持直连 GPU 的静态 AllGather、整数时隙容量与整时隙到达延迟。尚未实现 NDv2 交换机的无缓存转发与复制、跨时隙占用链路的分数容量、动态带宽或 AllToAll。当前样本规模适合做方法验证。应用到更大的真实网络前需要按目标拓扑补充示范与压力测试。
