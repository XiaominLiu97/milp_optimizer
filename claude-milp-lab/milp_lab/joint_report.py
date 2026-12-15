"""Build an offline snapshot and recompute each displayed ratio from raw records."""
import json
from pathlib import Path
import sys
from .joint_pipeline import ROOT, verify
from .joint_design import evaluate
from .storage import read_json


def format_ratio(value):
    return '—' if value is None else f'{value:.3f}×'


def export(run):
    state=read_json(run/'state.json')
    if state['status']!='completed' or verify(run)!=state['audit']:
        raise ValueError('Expected a complete and reproducible run')
    selector=read_json(run/'bundle/policy.json')['selector']
    rows=[json.loads(line) for line in (run/'measurements.jsonl').read_text(encoding='utf8').splitlines()]
    audit=state['audit']
    labels={'training':'训练集（拟合内）','validation':'验证集','configuration_test':'新配置测试','topology_test':'新拓扑测试'}
    verdict='通过' if audit['passed'] else '未通过'
    out=['# TE-CCL 联合实验 '+run.name,'',f"完整性核验通过，效果门槛{verdict}。共 {len(rows)} 次测量，其中 {audit['optimal']} 次最优，{audit['infeasible']} 次不可行，{audit['timeout']} 次限时。",
         '',f"累计进程内计时 {sum(r['pipeline_seconds'] for r in rows):.1f} 秒。训练种子 {state['design']['train_seeds']}，留出种子 {state['design']['eval_seeds']}。"]
    if state['design'].get('regions'):
        n=sum(r['stage']=='refine' for r in rows)
        sources='、'.join(g['source'] for g in state['design']['regions'])
        out+=['',f"联合包复用 {sources} 的 {n} 条训练复评。以上计数和计时含复用训练行，本轮新增 {len(rows)-n} 次独立留出测量。每个训练场景仅有其所属实验的种子。未使用既有验证和测试分数进行拟合。"]
        out+=['','原始实验记录包含 [团队运行](../'+state['source']+'/dashboard.html) 和 [区间复验](../'+state['design']['regions'][1]['source']+'/dashboard.html)。']
    elif state.get('source'):
        out+=['',f"独立复验复用 {state['source']} 的初筛提案，所有场景和计时均为本轮新生成，未调用 API。"]
    else:
        out+=['',f"Claude Code 调用 {len(state['agents'])} 次。{sum(a['status']=='approved' for a in state['agents'].values())} 次返回 approve=true。角色摘要仅用于查看提案，数值由原始记录重算。"]
    out+=['', '每项速度比为对照端到端时间除以联合策略时间。只纳入全部种子均同质量完成的场景，先取每组中位数，再取场景几何平均。回退时的差异属于重复计时波动。','',
          '| 数据集 | 后端启用 | 相对原模型 | 相对精简默认 | 相对上一版 |','|---|---:|---:|---:|---:|']
    details=[]
    for key,title in labels.items():
        stage='refine' if key=='training' else key
        res=evaluate([r for r in rows if r['stage']==stage],selector,key=='training')
        if res!=state['results'][key]:raise ValueError('UI differs from measurements')
        summary=' | '.join(f"{format_ratio(res['ratios'][k]['ratio'])} ({res['ratios'][k]['count']})" for k in ('total','increment','previous'))
        out.append(f"| {title} | {res['tuned']}/{len(res['cases'])} | {summary} |")
        details+=['','## '+title,'','| 场景 | 选择 | 原模型 s | 仅 MILP s | 仅后端 s | 上一版 s | 联合 s | 对仅 MILP | 对上一版 |','|---|---|---:|---:|---:|---:|---:|---:|---:|']
        for c in res['cases']:
            times=' | '.join(f"{c['seconds'][k]:.3f}" if k in c['seconds'] else '—' for k in ('reference','default','backend','previous','joint'))
            details.append(f"| {c['id']} | {c['route']} | {times} | {format_ratio(c['increment'])} | {format_ratio(c['previous'])} |")
    out+=['','括号内为完整配对场景数。训练没有上一版对照。default 为精简模型与默认 SCIP。','',
          '## 后端候选','']
    for name,params in state['profiles'].items():
        if state.get('source') and name not in state.get('finalists',[]):continue
        out.append('- '+name+'　'+('割与分支评分' if name=='scores' else '`'+json.dumps(params)+'`'))
    out+=details+['','## 证据','','[输入和划分](plan.json) · [逐次测量](measurements.jsonl) · [冻结记录](freeze.json) · [审计](audit.json) · [看板快照](dashboard.html)']
    if audit['passed']:
        out+=['','## 在新输入上使用','','```powershell',
              f"./run-joint-solver.ps1 -RunId {run.name} -InputFile examples/joint-mesh.json -OutputFile results/mesh.json",
              '```','','上面的命令从项目根目录运行。独立包无需 Claude Code，解压后在安装了 requirements.txt 依赖的环境里执行以下命令。','','```bash',
              'python solve.py --input joint-mesh.json --output result.json --warm-start off --time-limit 30',
              '```']
    (run/'report.md').write_text('\n'.join(out)+'\n',encoding='utf8')
    html=(ROOT/'joint-dashboard.html').read_text(encoding='utf8')
    html=html.replace('href="operators-dashboard.html"','href="../../../operators-dashboard.html"')
    html=html.replace('href="evolution-dashboard.html"','href="../../../evolution-dashboard.html"')
    payload=json.dumps(state,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')
    html=html.replace('poll();setInterval(poll,3000)',"live=false;render("+payload+");el('origin').hidden=true;document.querySelector('header button:last-child').hidden=true;document.querySelector('header label').hidden=true")
    (run/'dashboard.html').write_text(html,encoding='utf8')
    if audit['passed']:
        from zipfile import ZipFile, ZIP_DEFLATED
        bundle=run/'bundle'
        with ZipFile(run/'teccl-joint.zip','w',ZIP_DEFLATED) as package:
            for path in ['manifest.json',*read_json(bundle/'manifest.json')['sha256']]:
                package.write(bundle/path,path)
            for path in ('joint-mesh.json','joint-new.json','joint-links.json'):
                package.write(ROOT/'examples'/path,path)
            package.writestr('README.md','\n'.join(out[out.index('## 在新输入上使用'):])+
                '\n\n显式时域 AllGather，Mesh、DGX1、NDv2、DGX2。每个输入只求解一次。仅 status=optimal 且 feasible=true 为已校验最优调度。\n')
            package.write(run/'audit.json','audit.json')
        with ZipFile(run/'teccl-joint.zip') as package:
            if package.testzip() is not None:raise ValueError('Package checksum failure')
    print(run/'report.md')


if __name__=='__main__':
    for name in sys.argv[1:]:export(Path(name))
