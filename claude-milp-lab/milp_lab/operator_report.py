"""Independent replay and read-only views of operator trial artifacts."""
import hashlib
from itertools import product
import json
from pathlib import Path
from statistics import geometric_mean
from collections import defaultdict
from zipfile import ZipFile,ZIP_DEFLATED

from .backend_tuning import score, proven, same_quality
from .joint_pipeline import ROOT,digest,same_route
from .scip_selector import choose_profile
from .storage import read_json,write_json
from .operator_study import (SOURCE,SPLITS,IDS,make_actions,screen_selection,fit,paired,passed,failed)


def audit(run):
    d=read_json(run/'plan.json')
    f=read_json(run/'freeze.json')
    for key,rel in [('plan','plan.json'),('programs','programs.json'),('manifest','bundle/manifest.json')]:
        if digest(run/rel)!=f[key]:raise ValueError('Freeze changed '+rel)
    bundle=run/'bundle'
    for name,expected in read_json(bundle/'manifest.json')['sha256'].items():
        if digest(bundle/name)!=expected:raise ValueError('Bundle change '+name)
    spec=read_json(run/'programs.json')
    policy=read_json(bundle/'policy.json')
    if spec['programs']!=policy['programs']:raise ValueError('Programs differ')
    lines=(run/'measurements.jsonl').read_bytes().splitlines(keepends=True)
    rows=[json.loads(x) for x in lines]
    prefix=[line for line,r in zip(lines,rows) if r['stage'] in ('screen','train')]
    if lines[:len(prefix)]!=prefix or hashlib.sha256(b''.join(prefix)).hexdigest()!=f['training']:
        raise ValueError('Training prefix mismatch')
    stages={k:[r for r in rows if r['stage']==k] for k in ('screen','train',*SPLITS)}
    if sum(map(len,stages.values()))!=len(rows):raise ValueError('Unexpected stage')
    items=[x for key in ('training',*SPLITS) for x in d[key]]
    if len({x['id'] for x in items})!=len(items) or len({json.dumps(x['params'],sort_keys=True) for x in items})!=len(items):
        raise ValueError('Duplicate examples')
    if {x['params']['TopologyParams']['name'] for x in d['training']}&{x['params']['TopologyParams']['name'] for x in d['topology_test']}:
        raise ValueError('Topology overlap')
    actions=make_actions(spec['pair'])
    ranking,finalists=screen_selection(stages['screen'],actions,d['screen_limit'])
    champion=min(finalists,key=lambda k:score([r for r in stages['train'] if r['profile']==k],d['train_limit']))
    if finalists!=f['finalists'] or champion!=f['challenger']:raise ValueError('Selection mismatch')
    base=read_json(SOURCE/'bundle/policy.json')['selector']
    selector=fit(stages['train'],d,actions,finalists,base)
    if selector!=policy['selector']:raise ValueError('Selector differs')
    for key,group in stages.items():
        split='training' if key=='train' else key
        config=key if key in ('train','screen') else 'test'
        arms=actions if key=='screen' else (['v2']+finalists if key=='train' else ['v2','forced','adaptive'])
        ids=d['screen_ids'] if key=='screen' else [item['id'] for item in d[split]]
        expected=set(product(ids,d[config+'_seeds'],arms))
        if len(group)!=len(expected) or {(r['instance_id'],r['seed'],r['profile']) for r in group}!=expected:
            raise ValueError('Incomplete '+key)
        for identifier in ids:
            cases=[r for r in group if r['instance_id']==identifier]
            if len({r['effective_topology_sha256'] for r in cases})!=1:raise ValueError('Topology changed')
            for seed in d[config+'_seeds']:
                solved=[r for r in cases if r['seed']==seed and proven(r)]
                if solved and any(not same_quality(solved[0],r) for r in solved):raise ValueError('Proof mismatch')
        for r in group:
            action=r['profile']
            if (r['time_limit']!=d[config+'_limit'] or r['warm_start']['policy']!='off'
                    or r['verification_errors'] or r['objective'] is not None and not r['feasible']):
                raise ValueError('Invalid control or solution')
            expected_base=choose_profile(base,r['features'])
            if action=='adaptive':
                decision=choose_profile(selector,r['features'])
                if not same_route(decision,r['selection']):raise ValueError('Unexpected route')
            elif action=='v2':decision=expected_base
            else:decision=actions[champion if action=='forced' else action]
            if (set(r.get('operator_stats',{}))!=set(decision.get('operators',[]))
                    or r['settings']!=expected_base['settings'] or r['formulation']!=decision.get('formulation','candidate')):
                raise ValueError('Operator or model mismatch')
    results={'train':{k:paired(stages['train'],k) for k in finalists}}
    gates={}
    for k in SPLITS:
        results[k]={arm:paired(stages[k],arm) for arm in ('forced','adaptive')}
        gates[k]=passed(results[k]['adaptive'],k=='validation')
    if gates['validation']!=read_json(run/'validation.json')['passed']:raise ValueError('Validation changed')
    stats={}
    for op in IDS:
        trial=[r['operator_stats'][op] for r in stages['screen'] if op in r['operator_stats']]
        stats[op]={k:sum(x[k] for x in trial) for k in ('calls','actions','errors','seconds')}
    return dict(integrity=True,eligible=all(gates.values()) and not any(map(failed,rows)),gates=gates,
        experiments=len(rows),optimal=sum(r['status']=='optimal' for r in rows),
        infeasible=sum(r['status']=='infeasible' for r in rows),timeouts=sum(r['status']=='timelimit' for r in rows),
        callback_errors=sum(map(failed,rows)),screen_stats=stats,manifest=f['manifest']),results


def breakdown(run,results):
    """Descriptive slices frozen after selection. Beta is time per chunk on a physical link."""
    plan=read_json(run/'plan.json')
    links={}
    for line in (run/'measurements.jsonl').read_text(encoding='utf8').splitlines():
        row=json.loads(line)
        if row['profile']!='v2':continue
        meta=row['effective_topology']
        costs=[1e6/c for rr in meta['capacity'] for c in rr if c>0]
        links[row['instance_id']]=[round(min(costs),3),round(max(costs),3)]
    items={i['id']:i['params'] for k in SPLITS for i in plan[k]}
    groups=defaultdict(list)
    for split in SPLITS[1:]:
        for c in results[split]['forced']['cases']:
            p=items[c['id']]
            t=p['TopologyParams']
            for label in ('拓扑 '+t['name'],'块数 '+str(p['InstanceParams']['num_chunks']),
                          'α < 200 μs' if t['latency_us']<200 else 'α ≥ 200 μs',
                          '带宽倍率 < 1' if t['bandwidth_scale']<1 else '带宽倍率 ≥ 1',
                          '最慢链路 β < 1000 μs/块' if links[c['id']][1]<1000 else '最慢链路 β ≥ 1000 μs/块'):
                groups[label].append(c['ratio'])
    table=[]
    for label,values in groups.items():
        good=[x for x in values if x is not None]
        table.append([label,len(good),len(values),sum(x>1 for x in good),geometric_mean(good) if good else None])
    return dict(beta=links,groups=table)


def export(run):
    state=read_json(run/'state.json')
    a,results=audit(run)
    if a!=state['audit'] or results!=state['results']:raise ValueError('Displayed evidence changed')
    verdict='通过效果门槛' if a['eligible'] else '未达效果门槛，保留 v2'
    ratio=lambda x:'—' if x is None else f'{x:.3f}×'
    labels={'train':'训练复评','validation':'验证','configuration_test':'新配置测试','topology_test':'新拓扑测试'}
    report=['# TE-CCL 结构算子实验','',f"{verdict}。共 {a['experiments']} 次测量，{a['optimal']} 次最优、{a['infeasible']} 次不可行、{a['timeouts']} 次限时，{a['callback_errors']} 行回调异常。",
        '',f"按训练选出的固定组合为 `{state['challenger']}`，{len(state['certificates'])} 个局部区域有足够证据启用新算子。所有加速比的对照均为冻结的 v2。forced 强制启用候选，adaptive 仅在训练证据支持时启用。回退时的计时波动不属于算子收益。",
        '','| 集合 | 策略 | 完整场景 | 启用数 | 端到端速度比 |','|---|---|---:|---:|---:|']
    details=[]
    for stage,data in results.items():
        details+=['','## '+labels[stage],'','| 场景 | 组别 | 实际决策 | v2 秒 | 实验秒 | 速度比 | 状态 |','|---|---|---|---:|---:|---:|---|']
        for key,metric in data.items():
            report.append(f"| {labels[stage]} | {key} | {metric['count']}/{len(metric['cases'])} | {metric['enabled']} | {ratio(metric['geo'])} |")
            for c in metric['cases']:
                details.append(f"| {c['id']} | {key} | {c['route']} | {c['base']:.3f} | {c['seconds']:.3f} | {ratio(c['ratio'])} | {' / '.join(c['statuses'])} |")
    report+=['','## 五类算子的初筛行为','','统计包含单项与组合在两种模型上的调用，动作依次指固定变量、局部收界、提交割、接受解和完成分支。调用包含主动跳过。','','| 算子 | 调用 | 动作 | 回调秒 | 异常 |','|---|---:|---:|---:|---:|']
    for k,s in a['screen_stats'].items():
        report.append(f"| {k} | {s['calls']} | {s['actions']} | {s['seconds']:.4f} | {s['errors']} |")
    report+=['','每场景两个种子均同质量完成时，按双方耗时中位数之比计算，再取场景几何平均。包含建模、算子和原问题校验，不含进程启动。限时保留状态，不计完整证明速度比。']
    extra=breakdown(run,results)
    state['breakdown']=extra
    write_json(run/'breakdown.json',extra)
    report+=['','## 两个测试集合的固定组合分组','','同一输入分别进入不同维度，场景数量不能跨维度合计。β 为每块传输时间，由实际链路吞吐量取倒数。各维度共同变化，分组仅作描述。','','| 分组 | 同质量 / 总数 | 快于 v2 | 速度比 |','|---|---:|---:|---:|']
    for label,n,total,wins,geo in extra['groups']:
        report.append(f'| {label} | {n}/{total} | {wins} | {ratio(geo)} |')
    if (run/'branch-diagnostic.json').exists():
        b=read_json(run/'branch-diagnostic.json')
        state['branchProbe']=b
        report+=['','## 独立分支诊断','',f"关闭对称处理、预求解、分离与启发式后，分支规则执行 {b['operator']['stats']['branch']['actions']} 次，自定义和原生分别访问 {b['operator']['nodes']} 与 {b['control']['nodes']} 个节点。目标分别为 {b['operator']['objective']} 和 {b['control']['objective']}。仅做回调覆盖检查，未计入泛化结果。[记录](branch-diagnostic.json)"]
    report+=details+['','[算子程序](programs.json) · [冻结记录](freeze.json) · [输入参数](plan.json) · [逐行测量](measurements.jsonl) · [分组](breakdown.json) · [审计](audit.json)']
    if (run/'projection/audit.json').exists():
        state['projection']=read_json(run/'projection/state.json')
        report+=['','[第二轮独立投影实验](projection/report.md) 使用另一批输入，成绩单列。']
    (run/'report.md').write_text('\n'.join(report)+'\n',encoding='utf8')
    template=ROOT/'operators-dashboard.html'
    if template.exists():
        html=template.read_text(encoding='utf8')
        html=html.replace('href="evolution-dashboard.html"','href="../../../evolution-dashboard.html"')
        payload=json.dumps(state,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')
        (run/'dashboard.html').write_text(html.replace('startLive()', 'show('+payload+')',1),encoding='utf8')
        latest=run.parent/'latest.js'
        if latest.exists() and json.loads(latest.read_text(encoding='utf8').removeprefix('window.snapshot=').rstrip(';'))['id']==state['id']:
            temp=latest.with_suffix('.view')
            temp.write_text('window.snapshot='+payload+';',encoding='utf8')
            temp.replace(latest)
    with ZipFile(run/'research-bundle.zip','w',ZIP_DEFLATED) as z:
        for name in ['manifest.json',*read_json(run/'bundle/manifest.json')['sha256']]:
            z.write(run/'bundle'/name,name)
        z.write(run/'audit.json','audit.json')
        z.write(run/'report.md','report.md')
        for file in ('programs.json','freeze.json','plan.json','measurements.jsonl','breakdown.json','branch-diagnostic.json','dashboard.html'):
            if (run/file).exists():z.write(run/file,file)
        if 'projection' in state:
            for name in ('report.md','research-bundle.zip','audit.json','plan.json','measurements.jsonl','freeze.json'):
                z.write(run/'projection'/name,'projection/'+name)
        z.write(ROOT/'examples/joint-mesh.json','example.json')


def finalize(t):
    a,results=audit(t.run)
    if t.state['results']!=results:raise ValueError('Results mismatch')
    write_json(t.run/'audit.json',a)
    t.state.update(audit=a,status='completed')
    t.event('审计完成','独立候选通过' if a['eligible'] else '保留冻结 v2')
    export(t.run)


if __name__=='__main__':
    import sys
    export(Path(sys.argv[1]))
