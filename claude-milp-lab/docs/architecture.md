# 架构与接口边界

```mermaid
flowchart TD
  input[参数化 PySCIPOpt 模型 + domain + 实例划分] --> base[原始模型基线]
  base --> diagnose[诊断 Agent]
  diagnose --> form[Formulation Agent]
  diagnose --> tune[SCIP 配置 Agent]
  diagnose --> heuristic[专用算法 Agent]
  form --> proposal[结构化文件提案]
  tune --> proposal
  heuristic --> proposal
  proposal --> controller[Python controller: 路径及角色检查]
  controller --> worker[隔离子进程: 真实 SCIP + 原模型解检查]
  worker --> review[Verifier Agent]
  review --> gate[训练/验证集性能门槛]
  gate -->|下一轮反馈| form
  gate -->|下一轮反馈| tune
  gate -->|下一轮反馈| heuristic
  gate --> freeze[冻结候选]
  freeze --> test[一次性 holdout 验收]
  test --> report[Reporter Agent]
  test --> export[生产包导出: 未改善则保留基线]
  export --> online[业务参数 -> solve -> SCIP -> 原变量解]
```

Agent 彼此不直接共享上下文。controller 根据 Studio 保存的团队配置提供显式输入和历史反馈，保存完整实验记录。同一依赖层的候选提案可并行生成，测量串行执行。默认候选继承当轮 champion；设置 `base_from` 后可以继承已完成的上游候选，实现先重构模型、再调参的顺序搜索。继承的代码与提供给下游的测量结果对应同一候选版本。验证集胜出者成为下一轮 champion。

Studio 负责可视化编辑和查看结果，`team.py` 校验 DAG、角色阶段、工作区路径及上下文选择，`orchestrator.py` 执行配置。每次运行保存不可变团队快照；prompt、context 和 response 按工作区别名记录。UI 中改变连线影响真实执行顺序，改变节点坐标只影响布局。

每个 agent 都由真实 Claude Code CLI 启动。它只收到显式上下文，禁用文件/shell/MCP 工具；Claude Code 内部 StructuredOutput 工具仍用于提交提案。这样测试数据不会因为文件读取权限泄漏。代码运行和求解由 controller 负责，输出反馈进入下一次 agent 调用。

不同于对 MILP 的一般等价证明，本版保证的是受控文件边界、可复现的实测流程和有限样本上的检查。证明模型族等价需要人工数学审查、可信变换库或后续接入形式化证明器。

第一版专注改进时间到指定 gap（默认 0，证明最优）。如果目标是固定时间下尽可能优的 incumbent，需要另行实现相应的评分函数，不能把当前 wall-time 评分直接当成该目标。
