"""Summarize only persisted live observations, distinct from local replay."""
import argparse
import json
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument('run',type=Path)
a = p.parse_args()
run = a.run
def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))
release = read(run/'release.json')
assert release['backend'] == 'claude_code', 'Not a live run'
selected = release['selection_before_holdout']
history = read(run/'history.json')
compared = selected
if selected == 'baseline':
    attempted = [item['name'] for item in history if item.get('status') == 'evaluated']
    compared = attempted[-1] if attempted else None
table = []
baseline_table = []
for split in ('train','validation','test'):
    before_path = run/'measurements'/f'baseline-{split}.json'
    if not before_path.exists():
        continue
    before = read(before_path)
    for b in before:
        baseline_table.append(f"| {split} | {b['instance_id']} | {b['status']} | {b.get('solve_time', 0):.3f} | {b.get('objective')} | {b.get('gap')} | {b.get('feasible')} |")
    after_path = run/'measurements'/f'{compared}-{split}.json'
    if compared is None or not after_path.exists():
        continue
    after = read(after_path)
    assert len(before) == len(after), 'Unpaired measurement counts'
    for b,c in zip(before,after):
        assert (b['instance_id'],b['seed']) == (c['instance_id'],c['seed'])
        def seconds(row):
            return f"{row['solve_time']:.3f}" if row.get('solve_time') is not None else '—'
        def wall(row):
            return f"{row['process_wall_time']:.3f}" if row.get('process_wall_time') is not None else '—'
        table.append(f"| {split} | {b['instance_id']} | {b['status']} | {seconds(b)} | {c['status']} | {seconds(c)} | {wall(b)} → {wall(c)} | {c.get('feasible')} |")
statuses = [read(path) for path in run.glob('workspaces/**/call_status.json')]
usage = [read(path) for path in run.glob('workspaces/**/usage.json')]
cost = sum(item.get('total_cost_usd',0) for item in usage)
tokens = sum(item.get('usage',{}).get('input_tokens',0)+item.get('usage',{}).get('output_tokens',0) for item in usage)
roles = sorted({s['role'] for s in statuses})
gate = release['holdout']
audit = run.parents[1]/'exact-team-audit'/run.name/'audit.json'
audittext = ''
if audit.exists():
    checked = read(audit)
    audittext = f"后续 Codex 集成审查发现并修正了 NDv2 单机箱 no-copy 映射的额外变量；{len(checked['structural'])} 组结构覆盖、{len(checked['numerical'])} 组数值差分通过：{checked.get('passed',False)}。修正候选在 `../../exact-team-audit/{run.name}/candidate/`，属于审查后实验版本，不改变本次发布决定；独立 verifier 的原始拓扑判断有误，不能引用为全域正确性证据。"
speed = gate.get('speedup')
if selected == 'baseline':
    speed = None  # A baseline self-comparison is not an optimization result.
speedtext = '不可报告配对加速比' if speed is None else f'{speed:.3f}×（仅双方已证明最优的配对行，端到端平移几何平均）'
protocol_path = run/'split_protocol.json'
splittext = '本轮输入按 train/validation/test 分离，不声称未见拓扑泛化。'
if protocol_path.exists():
    protocol = read(protocol_path)
    splittext = '按拓扑类型划分：' + '；'.join(f"{key} = {', '.join(value)}" for key, value in protocol['groups'].items()) + '。三个集合拓扑类型不重叠；提案仅使用训练实例和训练测量，拓扑构造源码仍可见。验证用于控制器选择，最终测试后不继续优化。'
failures = '\n'.join(f"- {item['name']}：{item.get('review') or item.get('error') or item.get('status')}" for item in history if not item.get('selected'))
repair_errors = []
for path in sorted((run/'measurements').glob('*.mapping-agent-repair-*.json')):
    for row in read(path):
        if row.get('error'):
            repair_errors.append(f"- {path.stem} / {row['instance_id']}：{row['error']}")
if repair_errors:
    failures += '\n\n自动映射修复的实测错误：\n\n' + '\n'.join(repair_errors)
text = f'''# 新 Claude Code 团队实测

运行：`{run.name}`；真实 backend：`{release['backend']}`；选中：`{release['selected']}`；测试门槛通过：`{release['improved']}`。

执行了 {len(statuses)} 次独立 Claude Code 调用，角色：{', '.join(roles)}。成功 {sum(s['state']=='succeeded' for s in statuses)} 次。CLI 累计估计费用 ${cost:.4f}，记录 token 合计 {tokens}；自定义网关实际账单以提供方为准。

测试集指标：{speedtext}。100 倍目标未得到本轮证据支持。超时行不是完整求解时间，单列展示。

测试门槛结论：{'; '.join(gate.get('reasons',[])) or '通过'}。最终 bundle 使用 `{release['selected']}`，不能将候选训练收益称为已发布收益。

{splittext}

本次基线实测：

| 集合 | 实例 | 状态 | SCIP 秒 | 目标值 | Gap | 原模型校验 |
|---|---|---|---:|---:|---:|---|
{chr(10).join(baseline_table)}

候选对比：`{compared or '无候选'}`。仅列实际执行的配对；缺少验证/测试行表示该候选未进入该阶段，不用基线自身冒充候选结果。

| 集合 | 实例 | 原状态 | 原 SCIP 秒 | 候选状态 | 候选 SCIP 秒 | 原→候选进程端到端秒 | 原模型校验 |
|---|---|---|---:|---|---:|---|---|
{chr(10).join(table)}

数据源为本次 measurements，不是上一轮历史结果，也不是本地 deterministic replay。进程端到端含启动、建模、SCIP、映射和原模型校验；不能与只计 SCIP 的比值混用。

精确性：目标 Gap=0，完整 SCIP 搜索，候选解映射回冻结原模型校验。独立 agent 审查和有限数值测试不等于整个输入域的形式化证明。

未采用/跳过原因：

{failures or '无'}

本轮是否接续固定提案：`{(run/'seed_manifest.json').exists()}`。若为 True，生成阶段复用先前真实 agent 提案，映射修复和下游调用仍是真实 API；详见项目 RECOVERY_PROVENANCE.json。不能把接续修复称为独立从零发现。

{audittext}

生产入口：`bundle/solve.py`，无需 LLM/API key。逐 agent 方法、输入、响应和调用状态在 `workspaces/`；源码哈希和门槛在 `release.json`；失败/无变化/淘汰依据在 `history.json`。

实际网关路由可能使用本机预配置的同端点 fallback；所选 alias 和真实调用路由分别记录在 call_status.json 与 `.local/bridge-requests.jsonl`，不能把 Claude Code CLI 当作上游 Claude 模型名称。
'''
(run/'RESULTS.zh-CN.md').write_text(text,encoding='utf-8')
print(text[:600])
