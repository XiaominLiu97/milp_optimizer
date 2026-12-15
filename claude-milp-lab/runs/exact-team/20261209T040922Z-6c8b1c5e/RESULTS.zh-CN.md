# 新 Claude Code 团队实测

运行：`20261209T040922Z-6c8b1c5e`；真实 backend：`claude_code`；选中：`baseline`；测试门槛通过：`False`。

执行了 7 次独立 Claude Code 调用，角色：diagnostic, formulation, heuristic, reporter, tuning, verifier。成功 7 次。CLI 累计估计费用 $2.2798，记录 token 合计 399115；自定义网关实际账单以提供方为准。

测试集指标：1.638×（仅双方已证明最优的配对行，端到端平移几何平均）。100 倍目标未得到本轮证据支持。超时行不是完整求解时间，单列展示。

测试门槛结论：ndv2-h14 seed=0: candidate did not prove optimality。下表展示候选实验，最终 bundle 使用 `baseline`，不能将候选训练收益称为已发布收益。

| 集合 | 实例 | 原状态 | 原 SCIP 秒 | 候选状态 | 候选 SCIP 秒 | 原→候选进程端到端秒 | 原模型校验 |
|---|---|---|---:|---|---:|---|---|
| train | mesh-h6 | optimal | 0.209 | optimal | 0.037 | 0.871 → 0.596 | True |
| train | ndv2-h11 | timelimit | 30.001 | optimal | 2.806 | 32.280 → 3.850 | True |
| validation | mesh-h7 | optimal | 0.332 | optimal | 0.046 | 0.878 → 0.574 | True |
| validation | ndv2-h11-early | timelimit | 30.002 | optimal | 3.305 | 32.239 → 4.299 | True |
| test | mesh-h10 | optimal | 0.579 | optimal | 0.091 | 1.135 → 0.654 | True |
| test | ndv2-h14 | timelimit | 30.002 | timelimit | 30.001 | 33.911 → 32.289 | True |

数据源为本次 measurements，不是上一轮历史结果，也不是本地 deterministic replay。进程端到端含启动、建模、SCIP、映射和原模型校验；不能与只计 SCIP 的比值混用。

精确性：Gap=0，完整 SCIP 搜索，候选解映射回冻结原模型校验。独立 agent 审查和有限数值测试不等于整个输入域的形式化证明。该模型家族以前见过，本轮输入按 train/validation/test 分离，不声称未见拓扑泛化。

本轮是否接续固定提案：`True`。若为 True，生成阶段复用先前真实 agent 提案，映射修复和下游调用仍是真实 API；详见项目 RECOVERY_PROVENANCE.json。不能把接续修复称为独立从零发现。

后续 Codex 集成审查发现并修正了 NDv2 单机箱 no-copy 映射的额外变量；17 组结构覆盖、4 组数值差分通过：True。修正候选在 `../../exact-team-audit/20261209T040922Z-6c8b1c5e/candidate/`，属于审查后实验版本，不改变本次发布决定；独立 verifier 的原始拓扑判断有误，不能引用为全域正确性证据。

生产入口：`bundle/solve.py`，无需 LLM/API key。逐 agent 方法、输入、响应和调用状态在 `workspaces/`；源码哈希和门槛在 `release.json`；失败/无变化/淘汰依据在 `history.json`。

实际网关路由可能使用本机预配置的同端点 fallback；所选 alias 和真实调用路由分别记录在 call_status.json 与 `.local/bridge-requests.jsonl`，不能把 Claude Code CLI 当作上游 Claude 模型名称。
