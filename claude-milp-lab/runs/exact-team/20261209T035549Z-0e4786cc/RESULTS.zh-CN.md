# 新 Claude Code 团队实测

运行：`20261209T035549Z-0e4786cc`；真实 backend：`claude_code`；选中：`baseline`；测试门槛通过：`False`。

执行了 4 次独立 Claude Code 调用，角色：diagnostic, formulation, reporter, verifier。成功 4 次。CLI 累计估计费用 $1.1626，记录 token 合计 168403；自定义网关实际账单以提供方为准。

测试集指标：不可报告配对加速比。100 倍目标未得到本轮证据支持。超时行不是完整求解时间，单列展示。

| 集合 | 实例 | 原状态 | 原 SCIP 秒 | 候选状态 | 候选 SCIP 秒 | 原→候选进程端到端秒 | 原模型校验 |
|---|---|---|---:|---|---:|---|---|
| train | mesh-h6 | optimal | 0.204 | optimal | 0.204 | 0.842 → 0.842 | True |
| train | ndv2-h11 | timelimit | 30.001 | timelimit | 30.001 | 32.452 → 32.452 | True |
| validation | mesh-h7 | optimal | 0.278 | optimal | 0.278 | 0.893 → 0.893 | True |
| validation | ndv2-h11-early | timelimit | 30.001 | timelimit | 30.001 | 32.144 → 32.144 | True |
| test | mesh-h8 | optimal | 0.423 | optimal | 0.423 | 1.059 → 1.059 | True |
| test | ndv2-h12 | timelimit | 30.001 | timelimit | 30.001 | 32.289 → 32.289 | True |

数据源为本次 measurements，不是上一轮历史结果，也不是本地 deterministic replay。进程端到端含启动、建模、SCIP、映射和原模型校验；不能与只计 SCIP 的比值混用。

精确性：Gap=0，完整 SCIP 搜索，候选解映射回冻结原模型校验。独立 agent 审查和有限数值测试不等于整个输入域的形式化证明。该模型家族以前见过，本轮输入按 train/validation/test 分离，不声称未见拓扑泛化。

生产入口：`bundle/solve.py`，无需 LLM/API key。逐 agent 方法、输入、响应和调用状态在 `workspaces/`；源码哈希和门槛在 `release.json`；失败/无变化/淘汰依据在 `history.json`。

实际网关路由可能使用本机预配置的同端点 fallback；所选 alias 和真实调用路由分别记录在 call_status.json 与 `.local/bridge-requests.jsonl`，不能把 Claude Code CLI 当作上游 Claude 模型名称。
