"""Create the report from measured artifacts, without treating timeouts as solves."""
import json
from pathlib import Path
import re
from statistics import median

root = Path('results/exact_perf')
def read(name):
    return json.loads((root/f'{name}.json').read_text())
baseline = [read(f'baseline{s}') for s in range(3)]
final = [read('directmin0'), read('final1'), read('final2')]
table = []
for seed, (b, f) in enumerate(zip(baseline, final)):
    table.append(f"| {seed} | {b['solve_seconds']:.3f} | {f['solve_seconds']:.3f} | {b['solve_seconds']/f['solve_seconds']:.2f}× | {b['wall_seconds']:.3f} | {f['wall_seconds']:.3f} |")
for label in ['baseline0', 'baseline1', 'baseline2', 'directmin0', 'final1', 'final2']:
    schedule = read(label+'.schedule')
    assert schedule['3-Epochs_Required'] == 10
    assert abs(schedule['4-Collective_Finish_Time'] - .05) < 1e-9
    demands = {re.sub(r' met by epoch .*', '', key) for key in schedule['8-Chunk paths']}
    if label == 'baseline0':
        expected = demands
    assert demands == expected and len(demands) == 210
b, f = read('exact11_baseline'), read('exact11_final')
exact = f"原模型：{b['rows'][0]['status']}，{b['solve_seconds']:.3f} 秒，Gap={b['rows'][0]['gap']}；优化模型：{f['rows'][0]['status']}，{f['solve_seconds']:.3f} 秒，Gap={f['rows'][0]['gap']}。"
extra = []
for case in ['mesh_alltoall', 'dgx1', 'dgx2']:
    old, new = read(case+'_baseline'), read(case+'_final')
    extra.append(f"| {case} | {old['solve_seconds']:.4f} | {new['solve_seconds']:.4f} | {old['rows'][-1]['objective']} | {new['rows'][-1]['objective']} |")
report = f'''# TECCL 精确 MILP 优化实测（2026-12-09）

100 倍目标尚未达到。NDv2 三个随机种子的求解时间中位数从 {median(x['solve_seconds'] for x in baseline):.3f}s 降至 {median(x['solve_seconds'] for x in final):.3f}s，约 {median(x['solve_seconds'] for x in baseline)/median(x['solve_seconds'] for x in final):.2f} 倍；端到端中位数约 {median(x['wall_seconds'] for x in baseline)/median(x['wall_seconds'] for x in final):.2f} 倍。

## 测量范围

同一台机器、WSL Ubuntu-22.04、PySCIPOpt 6.3.0 / SCIP 10.0.2。串行运行，随机种子 0/1/2。使用当前仓库的原模型快照，不是 upstream Gurobi，也不是 agent team 的候选模型。保持节点 0 交换机语义、210 个非本地需求、输入容量、时隙及目标不变。未载入历史解，不含 CIP/诊断导出耗时；端到端含建模、搜索及调度输出，不含 Python 启动和 import。

## NDv2 原迭代流程

| 种子 | 原 SCIP 秒 | 优化 SCIP 秒 | 倍数 | 原端到端秒 | 优化端到端秒 |
|---|---:|---:|---:|---:|---:|
{chr(10).join(table)}

全部得到 10 时隙 / 50ms，需求集合完全一致。每次都有 9 时隙不可行的 SCIP 证明。迭代流程按原逻辑允许子问题找到首个可行解即停止；不将其描述成每个 PAPER 子问题都已证明最优。

## 固定 11 时隙、PAPER、Gap=0

{exact}

超时不能当作已求解，不能据此声称精确的求解完成时间比值。优化解目标为 -177600，原模型中固定全部物理变量后可扩展到原辅助变量，原始约束校验通过。

## 保留的修改及等价性

- 普通节点和非对称复制交换机：`b >= max(f_i)` 投影成所有 `b >= f_i`。消除 max 辅助变量和无用的反向约束；原辅助变量可由 `max(f_i)` 恢复。交换机对称分支的等式语义保留。
- 提前完成：二元需求的 `min(d_i)=1` 等价于每个 `d_i=1`。
- TOTAL_DEMAND：`max(sum(d_i)-(n-1),0)` 等于二元需求的 AND，用 `z<=d_i` 和 `z>=sum(d_i)-n+1` 精确表达。无需指示约束或大 M。
- 修复求解前文件热启动：`readSolFile` 后完整检查原始约束，再 `addSol`；非法解明确拒绝。热启动可用不代表所有实例更快，本表均为冷启动。

NDv2 11 时隙迭代子问题从 18,773 变量 / 23,522 约束减为 15,956 / 17,888。没有降低求解精度、缩小原可行域或替换为启发式算法。

## 验证

42 组精确差分用例覆盖三种目标、1/2 chunks、交换机复制/不复制、对称分支、瞬时/非瞬时交换机出链路、提前完成约束及不可行情形。比较精确最优值，并固定新解的物理变量验证其可扩展回原模型。另验证真实 NDv2 解映射，以及热启动接收/拒绝。

| 额外用例 | 原 SCIP 秒 | 优化 SCIP 秒 | 原最优目标 | 优化最优目标 |
|---|---:|---:|---:|---:|
{chr(10).join(extra)}

这些是有限回归，不能推断所有拓扑或规模都加速。AlltoAll formulation 本轮未改动。

## 已测试但未保留

需求变量别名合并缩小模型但 NDv2 更慢；SCIP feasibility emphasis 增加外层迭代次数；FAST presolve 更慢；关闭对称性检测无明显收益。保留 SCIP 默认策略。没有采用未经测量的参数组合。

## 复现

仓库目录下，WSL 使用 `PYTHONPATH=/mnt/d/teccl/wsl-packages`：

```bash
python3 benchmark_exact.py --baseline --output results/exact_perf/recheck_baseline.json
python3 benchmark_exact.py --output results/exact_perf/recheck_final.json
python3 test_exact_formulation.py
python3 run_exact_regressions.py
```

冻结原模型保存在 `tmp/exact_perf_baseline/teccl`，请保留它供差分复现使用。`source_hashes.json` 记录关键源码与输入 SHA256。逐子问题记录见本目录 JSON；参数消融实验也保留。

热启动 API 依据：[PySCIPOpt 6.3.0 Model 文档](https://pyscipopt.readthedocs.io/en/v6.3.0/api/model.html)。
'''
(root/'REPORT.md').write_text(report)
print(report.splitlines()[2])
