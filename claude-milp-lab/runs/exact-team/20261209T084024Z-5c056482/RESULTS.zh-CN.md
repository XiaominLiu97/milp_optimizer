# 新 Claude Code 团队实测

运行：`20261209T084024Z-5c056482`；真实 backend：`claude_code`；选中：`baseline`；测试门槛通过：`False`。

执行了 8 次独立 Claude Code 调用，角色：diagnostic, formulation, heuristic, reporter, tuning, verifier。成功 7 次。CLI 累计估计费用 $2.3573，记录 token 合计 395310；自定义网关实际账单以提供方为准。

测试集指标：不可报告配对加速比。100 倍目标未得到本轮证据支持。超时行不是完整求解时间，单列展示。

测试门槛结论：No candidate passed selection。最终 bundle 使用 `baseline`，不能将候选训练收益称为已发布收益。

按拓扑类型划分：train = Mesh；validation = DGX1；test = DGX2。三个集合拓扑类型不重叠；提案仅使用训练实例和训练测量，拓扑构造源码仍可见。验证用于控制器选择，最终测试后不继续优化。

本次基线实测：

| 集合 | 实例 | 状态 | SCIP 秒 | 目标值 | Gap | 原模型校验 |
|---|---|---|---:|---:|---:|---|
| train | train-mesh-h6 | optimal | 0.220 | -36600.0 | 0.0 | True |
| train | train-mesh-h8 | optimal | 0.390 | -51000.0 | 0.0 | True |
| train | train-mesh-h10 | optimal | 0.588 | -65400.0 | 0.0 | True |
| validation | validation-dgx1-h6 | optimal | 0.140 | -31200.0 | 0.0 | True |
| validation | validation-dgx1-h8 | optimal | 0.219 | -42400.0 | 0.0 | True |
| validation | validation-dgx1-h10 | optimal | 0.251 | -53600.0 | 0.0 | True |
| test | test-dgx2-h6 | optimal | 2.532 | -496000.0 | 0.0 | True |
| test | test-dgx2-h8 | optimal | 2.772 | -694400.0 | 0.0 | True |
| test | test-dgx2-h10 | optimal | 5.004 | -892800.0 | 0.0 | True |

候选对比：`r1-milp_projection.mapping-agent-repair`。仅列实际执行的配对；缺少验证/测试行表示该候选未进入该阶段，不用基线自身冒充候选结果。

| 集合 | 实例 | 原状态 | 原 SCIP 秒 | 候选状态 | 候选 SCIP 秒 | 原→候选进程端到端秒 | 原模型校验 |
|---|---|---|---:|---|---:|---|---|
| train | train-mesh-h6 | optimal | 0.220 | optimal | 0.034 | 0.814 → 0.564 | True |
| train | train-mesh-h8 | optimal | 0.390 | optimal | 0.055 | 0.998 → 0.626 | True |
| train | train-mesh-h10 | optimal | 0.588 | optimal | 0.083 | 1.199 → 0.652 | True |

数据源为本次 measurements，不是上一轮历史结果，也不是本地 deterministic replay。进程端到端含启动、建模、SCIP、映射和原模型校验；不能与只计 SCIP 的比值混用。

精确性：目标 Gap=0，完整 SCIP 搜索，候选解映射回冻结原模型校验。独立 agent 审查和有限数值测试不等于整个输入域的形式化证明。

未采用/跳过原因：

- r1-scip_parameters：no_change
- r1-scip_backend：no_change
- r1-milp_projection.mapping-agent-repair：REJECT (veto) of the proposed candidate. The formulation change in model.py is mathematically sound, but mapping.py is provably incorrect on the full parameter domain: it reconstructs aux_var names that the frozen/original model never creates, violating the "exactly matching keys / complete original variable set" contract. Empirical training success does not rescue it because the three Mesh training instances contain no switch nodes.

1) WHAT IS CORRECT. Projection branch (ordinary node): the original emits aux = max_{v: cap[i][v]>0}(flow[s][i][v][c][k]) via addConstr's binary path (all flow vars are 'I' with bounds [0,1], so they count as binary), giving aux >= each outflow AND aux <= sum(outflows), plus buffer >= aux. Since aux>=0, buffer >= every individual outflow implies buffer >= max = aux, so the (flow,buffer) projection is exact. Lifting sets aux := max_v flow, which satisfies both the equality and the bound rows. Switch-copy non-symmetric branch: incoming = sum_j flow[s][j][i][c][k-alpha-1-beta] over existing shifted arcs; replacing incoming >= aux by incoming >= flow[s][i][v][c][k] per arc is equivalent for the same reason. Copy legality b=1,f1=f2=1 is preserved because per-arc rows are kept, not a summed row. Untouched branches are correctly preserved: symmetry=True equality (incoming==aux, NOT an upper bound), switch_copy=False sum branch, use_one_less_epoch fixed min==1, TOTAL_DEMAND objective aux. The isinstance(out_flow, Var) guard matches the s==j skip in initialize_variables (max over {} union {0-placeholders} equals max over real vars since flows are 0/1). Counts are self-consistent: h6 n_vars 2748->2262 (-486 removed GPU aux) and n_cons 3642->2502 (-1140 +960 per-arc rows); h8/h10 follow the same pattern. Optima -36600/-51000/-65400 equal reference exactly, status optimal, gap 0, feasible, verification_errors empty — comparison eligibility holds.

2) COUNTEREXAMPLES IN mapping.py.
(a) switch_copy=false, any topology with switches (NDv2 chassis>=2, DGX2; default switch_copy=True makes false reachable in-domain). The original NEVER creates switch-node aux names (the no-copy sum branch adds none), yet the reconstruction loop iterates all i in range(num_nodes) including switch nodes and inserts out['aux_var_<s>_<switch>_<c>_<k>'] = 0.0. Keys then exceed the original variable set -> hard mapping failure. This case is untested here (Mesh has no switches).
(b) symmetry=true with switches. Only the equality-branch switch aux survives in the solved model; the original also created GPU-node aux at k in {num_epochs-1-alpha_num_back-beta_num_back .. num_epochs-1} for GPU_SWITCH/GPU_GPU arcs (the not_necessary_k pruning). Those GPU aux are projected away AND absent from values, so the mapping fabricates them as max over an empty arc set = 0.0. But the true original value is max_v flow[s][i][v][c][num_epochs-1], which can be 1 when a GPU transmits in the final epoch (a GPU->GPU last-hop transfer needs no post-arrival epochs). So the reconstructed value is wrong, not just extra.
(c) Even for names that SHOULD exist, the index closure is under-determined: num_chunks/num_epochs come only from buffer_/flow_ indices actually present, while the original grid uses InstanceParams.num_chunks and num_epochs directly; if some chunk or trailing epoch yields no surviving name, the loop misses required aux names entirely.

3) ACTIONABLE REPAIR OBLIGATION. Do not infer topology/timing from incumbent names. Derive num_nodes/num_chunks/num_epochs, capacity>0 arcs, switch_indices, alpha/beta_num_back and the not_necessary_k pruning from params via the frozen normalized_input/make_formulation logic (self-contained, no sibling-module import), and emit an aux name ONLY where the original constructor branch created it: always for non-switch nodes, and for switch nodes only when switch_copy and not symmetry. For each emitted name compute mx = max over v with capacity[i][v]>0 of flow[s][i][v][c][k], treating a missing/pruned flow name as 0 (never adding names for pruned k). Pass through the symmetry-equality switch aux and all retained vars unchanged. Add explicit NDv2/DGX2 switch cases with switch_copy=false and symmetry=true to the check matrix before reapproval.

Because the mapping obligation fails on in-domain configurations and the claim of full-domain equivalence is unsupported by the switch-free training evidence, I cannot approve.

本轮是否接续固定提案：`False`。若为 True，生成阶段复用先前真实 agent 提案，映射修复和下游调用仍是真实 API；详见项目 RECOVERY_PROVENANCE.json。不能把接续修复称为独立从零发现。



生产入口：`bundle/solve.py`，无需 LLM/API key。逐 agent 方法、输入、响应和调用状态在 `workspaces/`；源码哈希和门槛在 `release.json`；失败/无变化/淘汰依据在 `history.json`。

实际网关路由可能使用本机预配置的同端点 fallback；所选 alias 和真实调用路由分别记录在 call_status.json 与 `.local/bridge-requests.jsonl`，不能把 Claude Code CLI 当作上游 Claude 模型名称。
