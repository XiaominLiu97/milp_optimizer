# TECCL AllGather 初始模型

Studio 中选择 `teccl_allgather`。它来源于当前工作区 `TE-CCL-main` 的实际 SCIP 实现：`allgather.py`、`base_formulation.py`、`scip_backend.py` 及拓扑类。来源哈希保存在模型目录的 `SOURCE_PROVENANCE.json`，MIT 许可同时保留在源码和 `LICENSE.TECCL` 中。

`model.py` 自包含，直接返回 PySCIPOpt Model。它提取原实现的建模步骤，不执行原来的 `encode_problem()`，避免建模时就开始优化。原变量、约束、目标函数以及拓扑细节均通过与原代码的差分检查验证。

## 当前接入范围

- AllGather 的单个、显式 epoch horizon MILP，支持原目标类型 1、2、3。
- 支持 Mesh、DGX1、NDv2、DGX2，以及原 `use_one_less_epoch` 约束。
- 不包含外层 horizon 迭代搜索、A*、AlltoAll、上一轮 buffer、文件 warmstart 和调度后处理。

原实现中的 Mesh 相邻编号跨行连接、NDv2 两机箱节点 0 作为交换机等细节均被保留。接入层不会以“修正拓扑”为由改变原问题。

## 参数与样本

`params.json` 是小型 Mesh 验收参数，4 个节点、每节点 1 个 chunk、4 个 epoch，PAPER 目标最优值为 `-4600`。这不是通信耗时秒数。

默认 `instances.json` 使用 6 个不同的 Mesh 实例，分别改变 chunk 数、horizon、epoch multiplier，划分为 train / validation / test。它用于快速检查优化流程。仅改变 chunk_size 可能被自动 epoch 缩放抵消，因此没有用这种方式虚构样本差异。

`params.ndv2.json` 和 `instances.ndv2.json` 提供现有 NDv2 方向的参数及替代样本。要做 NDv2 专用优化，应复制模型项目为独立项目，再把该实例集设为其 `instances.json`，在 Studio 中选择该项目并重新测量。Mesh 上的效果不能当作 NDv2 加速证据。

该项目没有固定 Demo 提案。真实搜索请选择 **Live / Claude Code**；API 已配置时界面默认选择 Live。开始实验前仍可修改 prompt、上下文、模型、SCIP 时间预算与验收要求。

## Agent 模型选择

工作流上方的 **分别选模型** 可为每个 agent 选择不同模型；**统一选模型** 将一个模型应用到所有节点。每个节点的配置面板也可以单独修改模型。

选择随团队配置保存并冻结到实验快照。运行记录中的 `context.json`、`invocation.json` 和事件会记录实际选择的模型。网关模型列表只说明可用名称，真实工具调用能力由执行结果验证；默认 `kimi-k2.7-code` 已通过实际 Claude Code 结构化调用检查。

生产包继续使用 `solve(params)`；它不需要模型网关或 Claude Code。原始变量解可以用于后续调度生成，但本版未把 TECCL 调度输出工具打包到生产包。
