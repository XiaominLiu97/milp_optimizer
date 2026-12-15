# 新 Claude Code 团队实测

运行：`20261209T081132Z-70add8a5`；真实 backend：`claude_code`；选中：`baseline`；测试门槛通过：`False`。

执行了 5 次独立 Claude Code 调用，角色：diagnostic, formulation, reporter, verifier。成功 5 次。CLI 累计估计费用 $1.1879，记录 token 合计 201172；自定义网关实际账单以提供方为准。

测试集指标：不可报告配对加速比。100 倍目标未得到本轮证据支持。超时行不是完整求解时间，单列展示。

测试门槛结论：No candidate passed selection。最终 bundle 使用 `baseline`，不能将候选训练收益称为已发布收益。

按拓扑类型划分：train = Mesh；validation = DGX1；test = DGX2。三个集合拓扑类型不重叠；提案仅使用训练实例和训练测量，拓扑构造源码仍可见。验证用于控制器选择，最终测试后不继续优化。

本次基线实测：

| 集合 | 实例 | 状态 | SCIP 秒 | 目标值 | Gap | 原模型校验 |
|---|---|---|---:|---:|---:|---|
| train | train-mesh-h6 | optimal | 0.227 | -36600.0 | 0.0 | True |
| train | train-mesh-h8 | optimal | 0.396 | -51000.0 | 0.0 | True |
| train | train-mesh-h10 | optimal | 0.558 | -65400.0 | 0.0 | True |
| validation | validation-dgx1-h6 | optimal | 0.148 | -31200.0 | 0.0 | True |
| validation | validation-dgx1- | optimal | 0.195 | -42400.0 | 0.0 | True |
| validation | validation-dgx1-h10 | optimal | 0.260 | -53600.0 | 0.0 | True |
| test | test-dgx2-h6 | optimal | 2.598 | -496000.0 | 0.0 | True |
| test | test-dgx2-h8 | optimal | 3.101 | -694400.0 | 0.0 | True |
| test | test-dgx2-h10 | optimal | 5.823 | -892800.0 | 0.0 | True |

候选对比：`r1-milp_projection`。仅列实际执行的配对；缺少验证/测试行表示该候选未进入该阶段，不用基线自身冒充候选结果。

| 集合 | 实例 | 原状态 | 原 SCIP 秒 | 候选状态 | 候选 SCIP 秒 | 原→候选进程端到端秒 | 原模型校验 |
|---|---|---|---:|---|---:|---|---|
| train | train-mesh-h6 | optimal | 0.227 | error | 0.058 | 0.780 → 0.664 | False |
| train | train-mesh-h8 | optimal | 0.396 | error | 0.054 | 0.959 → 0.602 | False |
| train | train-mesh-h10 | optimal | 0.558 | error | 0.088 | 1.096 → 0.750 | False |

数据源为本次 measurements，不是上一轮历史结果，也不是本地 deterministic replay。进程端到端含启动、建模、SCIP、映射和原模型校验；不能与只计 SCIP 的比值混用。

精确性：目标 Gap=0，完整 SCIP 搜索，候选解映射回冻结原模型校验。独立 agent 审查和有限数值测试不等于整个输入域的形式化证明。

未采用/跳过原因：

- r1-scip_parameters：Required upstream agent failed or rejected its proposal
- r1-scip_backend：Required upstream agent failed or rejected its proposal
- r1-milp_projection：REJECTED: The projected model.py is mathematically sound (upper-bound max projection preserves feasibility/objective on all branches), but mapping.py CANNOT recover the original variable set, so every measured row fails verification with "Solution variable mismatch" (missing=[], extra=[aux_var_*]). Three independent defects in map_solution cause this.

自动映射修复的实测错误：

- r1-milp_projection.mapping-agent-repair-train / train-mesh-h6：NameError: name 'v' is not defined
- r1-milp_projection.mapping-agent-repair-train / train-mesh-h8：NameError: name 'v' is not defined
- r1-milp_projection.mapping-agent-repair-train / train-mesh-h10：NameError: name 'v' is not defined

本轮是否接续固定提案：`False`。若为 True，生成阶段复用先前真实 agent 提案，映射修复和下游调用仍是真实 API；详见项目 RECOVERY_PROVENANCE.json。不能把接续修复称为独立从零发现。



生产入口：`bundle/solve.py`，无需 LLM/API key。逐 agent 方法、输入、响应和调用状态在 `workspaces/`；源码哈希和门槛在 `release.json`；失败/无变化/淘汰依据在 `history.json`。

实际网关路由可能使用本机预配置的同端点 fallback；所选 alias 和真实调用路由分别记录在 call_status.json 与 `.local/bridge-requests.jsonl`，不能把 Claude Code CLI 当作上游 Claude 模型名称。
