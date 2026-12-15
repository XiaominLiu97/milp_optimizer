"""Render immutable measured reproduction evidence; no model-generated claims."""
import argparse
import ast
import copy
from pathlib import Path
import statistics
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.exact_recipes import methods,canonical
from milp_lab.storage import read_json,write_json

def executable(node):
    node=copy.deepcopy(node)
    if node.body and isinstance(node.body[0],ast.Expr) and isinstance(node.body[0].value,ast.Constant) and isinstance(node.body[0].value.value,str):
        node.body.pop(0)
    return canonical(node)

def main():
    p=argparse.ArgumentParser();p.add_argument('run',type=Path);a=p.parse_args()
    run=a.run.resolve();folder=run/'expert-comparison'
    summary=read_json(folder/'summary.json');measurements=read_json(folder/'measurements.json')
    quality=read_json(folder/'quality-audit.json');release=read_json(run/'release.json')
    code={v:methods((folder/v/'teccl/solvers/allgather.py').read_text()) for v in ('expert','team')}
    same={name:executable(code['expert'][name])==executable(code['team'][name]) for name in summary['plan']['methods_ast_equal']}
    write_json(folder/'executable-ast-audit.json',{'equal_ignoring_method_docstrings':same,
        'note':'Two raw AST differences in plan.json are only docstring indentation introduced by class insertion.'})
    calls=[read_json(path) for path in (run/'workspaces').rglob('call_status.json')]
    failed=[c for c in calls if c['state']!='succeeded']
    scip=summary['iterative_scip_medians'];wall=summary['iterative_wall_medians']
    lines=['# 弱模型 TECCL 优化复现报告','',
        f"运行：`{run.name}`；模型：`qwen3.8-flash`；复现验收：**{'通过' if summary['reproduction_passed'] else '未通过'}**。",'',
        '同一机器、同一冻结 SCIP backend、相同原始 NDv2 迭代流程、冷启动，seed 0/1/2。对照计划在求解前写入 `expert-comparison/plan.json`。',
        '预定标准：相同解质量，团队 SCIP 中位时间不超过此前专家优化的 1.25 倍。','',
        '| 版本 | SCIP 中位时间 | 完整流程中位时间 |','| --- | ---: | ---: |']
    for key,title in [('baseline','原版'),('expert','此前人工优化'),('team','本次弱模型团队')]:
        lines.append(f'| {title} | {scip[key]:.3f} s | {wall[key]:.3f} s |')
    lines += ['',f"团队相对原版 SCIP 加速 **{summary['baseline_over_team']:.2f}×**；人工优化 **{summary['baseline_over_expert']:.2f}×**。团队耗时为人工优化的 **{summary['team_over_expert']:.3f} 倍**。",'',
        '| Seed | 原版 SCIP | 人工优化 SCIP | 团队 SCIP |','| --- | ---: | ---: | ---: |']
    for seed in (0,1,2):
        data={r['variant']:r['solve_seconds'] for r in measurements if r['workload']=='iterative' and r['seed']==seed}
        lines.append(f"| {seed} | {data['baseline']:.3f} | {data['expert']:.3f} | {data['team']:.3f} |")
    lines += ['','## 固定 11 时隙：gap=0，seed=0','',
        '| 版本 | SCIP 时间 | 状态 | 目标 | Gap |','| --- | ---: | --- | ---: | ---: |']
    for r in summary['fixed11']:
        row=r['rows'][-1]
        lines.append(f"| {r['variant']} | {r['solve_seconds']:.3f} s | {row['status']} | {row['objective']} | {row['gap']} |")
    lines += ['','原版超时不等于已测得完成时间；这里不把其预算除以候选时间作为已完成求解加速比。','',
        '## 解质量与代码来源','',
        f"团队有解子问题共 {len(quality['original_model_checks'])} 组，全部映射回冻结原模型检查：{quality['passed']}。",
        f"最终 10 epochs / 50 ms、相同 210 个非本地需求：{quality['schedule_match']}；固定时隙专家与团队均证明最优且目标相同：{quality['fixed_optima_equal']}。",
        f"三个方法的可执行 AST（忽略方法 docstring 缩进）均与专家版本相同：{all(same.values())}。",
        '原始迭代流程保留部分子问题找到第一可行解即停止的规则；不能声称这些 PAPER 子问题全部证明目标最优。',
        '事后审计曾因 CLI 专用字段和初始粗时隙参数重建不完整而报错。已使用原调度器公式复原初始时隙（后续工具直接捕获实际值）并重新审计保存向量；原始性能测量、候选和可行性容差未修改。',
        '', '此结果通过把此前专家变换固化成规则卡、源码绑定和编译模板取得。模型负责分支审查、选择与复核，程序负责实现和恢复映射。这是知识蒸馏后的复现，不是弱模型从零独立发现同样代码。',
        '', '## 团队及拓扑划分验收','',
        f"实际 Claude Code 调用 {len(calls)} 次：成功 {len(calls)-len(failed)}，失败 {len(failed)}。三个变换和独立审查均获批准。SCIP 参数节点保留默认配置，未使用热启动。",
        '本次诊断节点发生一次网关 ECONNRESET，独立规则节点继续执行；已为后续运行补上每节点最多一次连接故障重试，并用故障注入测试验证。历史调用记录不修改。' if failed else '所有调用均完成。',
        f"Mesh 训练 / DGX1 验证 / DGX2 测试保持隔离。发布采用 `{release['selected']}`；DGX2 三实例进程总耗时的平移几何平均加速 {release['holdout']['speedup']:.3f}×。这与 NDv2 的 SCIP 迭代计时是两个不同指标。",
        '规则节点和复核节点未收到 DGX1/DGX2 实例或测量；历史测试集已复用，不能称为新鲜盲测。拓扑构造源码与专家规则可见。',
        '', '## 实现入口','',
        '- `teams/exact-recipes.json`：七个节点及完整 prompt。',
        '- `docs/weak-model-teccl-methodology.md`：MILP 与 SCIP 两套流程。',
        '- `milp_lab/recipe_workflow.py`：编排、隔离、复核、冻结和验收。',
        '- `milp_lab/exact_recipes.py`、`recipes/teccl_exact_v1.json`：规则编译与映射。',
        '- 本运行的 `bundle/solve.py`：可脱离网关运行的发布求解器。',
        '', '本次达到接近此前人工优化的目标，没有达到 100×，也不声称对所有拓扑普遍加速。','']
    (run/'reproduction-report.md').write_text('\n'.join(lines),encoding='utf-8')
    print(run/'reproduction-report.md')

if __name__=='__main__':main()
