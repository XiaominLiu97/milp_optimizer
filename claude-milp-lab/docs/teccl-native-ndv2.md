# 原生 TE-CCL NDv2 AllGather

Studio 当前项目是 `teccl_allgather_ndv2`。本地源码没有 NDv3 拓扑类。这次固定为原生双机箱 NDv2：16 个拓扑节点，0 号是交换机，1 至 15 号是需求端。每端一个 chunk 时共有 210 项非本地需求。保留源模型的单向链路、交换机复制、容量和延迟规则；未更改 TE-CCL 源码。

## 优化方法

生产包仍用 PySCIPOpt 建模并调用 SCIP 求解。候选模型消去了 GPU 最大流量辅助变量，用下一轮 buffer 代替中间需求变量。对于跨机箱需求，每个方向只有一条跨机箱链路。在可用的最迟发送时刻之前，远端已收到的数据必须跨过这条链路。把这组由原模型蕴含的不等式显式加入模型，可以收紧 LP 松弛。求解后恢复全部原变量，重建原模型检查可行性和目标。没有使用 Mesh 公式、结果缓存、热启动或预先给定的最优目标。

## 本机实测

相同参数、随机种子 0、零目标 gap、每例求解时限 30 秒。表中耗时包括工作进程创建、建模、SCIP 和原模型验解。六例均使用 PAPER 目标、每个需求端一个 chunk、慢链路定义的 0.005 秒时隙。`shorter` 是源代码的提前一轮完成约束。对照是同一固定时隙数的子问题，未计 TE-CCL 外层搜索时隙数的耗时。

| 数据集 | 实例 | 原版状态 | 原版剩余 gap | 重构状态 | 重构目标 | 重构端到端 |
|---|---|---|---:|---|---:|---:|
| 训练 | ndv2-2ch-c1-h11 | timelimit | 7.96% | optimal | -177600 | 2.76 s |
| 训练 | ndv2-2ch-c1-h12 | timelimit | 7.68% | optimal | -198600 | 3.01 s |
| 验证 | ndv2-2ch-c1-h11-shorter | timelimit | 7.67% | optimal | -177600 | 2.49 s |
| 验证 | ndv2-2ch-c1-h13 | timelimit | 7.06% | optimal | -219600 | 3.42 s |
| 留出 | ndv2-2ch-c1-h12-shorter | timelimit | 6.95% | optimal | -198600 | 2.81 s |
| 留出 | ndv2-2ch-c1-h14 | timelimit | 5.54% | optimal | -240600 | 3.98 s |

单独将 H11 训练实例的双方 SCIP 时限提高到 300 秒，原版调用耗时 300.94 秒，重构版耗时 2.67 秒。原版到时仍未证到最优，gap 为 5.443%。本次评测达到最优证明的耗时比下界为 112.37×，无法给出精确比值。 这是单个实例、单种子的审计，不能外推至全部 NDv2 输入。

另外直接调用两个导出包的 `solve(params)`，留出实例 ndv2-2ch-c1-h14 上，原版耗时 31.37 秒，状态 timelimit；优化包耗时 4.16 秒，状态 optimal。没有使用超时罚分估算生产加速。

## 正确性与适用范围

候选只按两组训练数据选择，此后固定文件摘要。两组验证和两组留出数据均通过原模型验解。单独保留的 H10-shorter 不可行回归在两版上均被 SCIP 判为不可行。两份历史 SCIP 调度仅用于反向校验：从归档原始 CIP 还原各自时隙时长，核对全部原约束行，再投影到候选并还原原变量，两次均与历史解完全一致。

发布包的输入域要求双机箱 NDv2，上述性能证据限于这里实测的输入。多 chunk、其他时隙策略、四机箱或其他拓扑需要独立基准。这里测的是生成并验证调度所需的计算时间，没有测试真实 GPU 通信速度。

## 使用

优化包在 `releases/teccl-ndv2-v1/optimized`，原版对照在 `releases/teccl-ndv2-v1/bundle`。在项目根目录、使用已有 WSL 环境即可运行以下命令。

```bash
.venv-linux/bin/python releases/teccl-ndv2-v1/optimized/solve.py --params examples/teccl_allgather_ndv2/params.json --output ndv2-result.json --time-limit 30
```

以 Python 导入优化包的 `solve(params, time_limit=30)` 也是同一条 SCIP 路径，不需要密钥。所有原始跑分、校验与候选选择记录都在 `runs/ndv2-native-scip-v1`。

## 后续 Agent 实验

Studio 已选择 teccl_allgather_ndv2。项目下 seed_candidate 存放本次通过验收的 model.py、mapping.py 及文件摘要。下一次运行 Live 模式时，在当前团队配置下，第一轮模型重构会提交这份本地候选，仍需通过原始基线对照、独立审查、验证与留出验收。后续轮次继续由 Agent 提出修改。使用本地候选不会替换项目的原始模型，不改变其他项目。

后续若根据这批结果继续调整模型，请另留新的目标业务实例做最终盲测。当前六组集中在固定 chunk 数和同一拓扑，尤其值得补充不同 chunk 数、链路时隙策略或真实生产参数。
