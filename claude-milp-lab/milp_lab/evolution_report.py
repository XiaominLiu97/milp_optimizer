"""Rebuild the comparison from raw paired observations before showing a verdict."""
import json,hashlib,sys,math
from itertools import product
from statistics import geometric_mean,median
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
from .evolution_study import (ROOT,SOURCE,read_json,write_json,restore,SPLITS,shortlist,
                             summarize,digest,action,IDS,passed,proven,pick,choose_profile)
from .backend_tuning import same_quality
from .evolution_kernel import compile_algorithm
from .joint_pipeline import same_route

def audit(run):
    freeze=read_json(run/'freeze.json')
    d=read_json(run/'plan.json')
    if digest(run/'plan.json')!=freeze['plan'] or digest(SOURCE/'bundle/manifest.json')!=freeze['source']:raise ValueError('Input changes')
    items=[x for k in ('train',*SPLITS) for x in d[k]]
    canon=lambda x:json.dumps(x['params'],sort_keys=True)
    if len(set(map(canon,items)))!=len(items) or len({x['id'] for x in items})!=len(items):raise ValueError('Repeated input')
    tops=lambda k:{x['params']['TopologyParams']['name'] for x in d[k]}
    if tops('topology_test')&(tops('train')|tops('validation')):raise ValueError('Topology reused')
    b=run/'bundle'
    if digest(b/'manifest.json')!=freeze['manifest']:raise ValueError('Manifest changed')
    policy=read_json(b/'policy.json')
    source=read_json(SOURCE/'bundle/policy.json')
    if policy['selector']!=source['selector']:raise ValueError('Selector changed')
    for folder in (b,SOURCE/'bundle',run/'seed-sandbox',run/'mutant-sandbox',run/'refine'):
        for name,h in read_json(folder/'manifest.json')['sha256'].items():
            if digest(folder/name)!=h:raise ValueError('Changed file '+name)
            if folder not in (b,SOURCE/'bundle') and name!='policy.json' and digest(b/name)!=h:raise ValueError('Implementation changed '+name)
    rounds={}
    for gen,h in freeze['programs'].items():
        if digest(run/(gen+'.json'))!=h:raise ValueError('Changed programs')
        r=rounds[gen]=read_json(run/(gen+'.json'))
        if r['programs']!=policy['generations'][gen]:raise ValueError('Unfrozen programs')
        for key,src in r['programs'].items():compile_algorithm(key,src)
        for folder in (run/(gen+'-sandbox'),run/'refine'):
            if read_json(folder/'policy.json')['generations'][gen]!=r['programs']:raise ValueError('Training program mismatch')
    gens=d.get('generations',['seed','mutant'])
    if set(gens)!=set(rounds):raise ValueError('Generation mismatch')
    for parent,child in zip(gens,gens[1:]):
        if rounds[child]['train']!=read_json(run/(parent+'-feedback.json')):raise ValueError('Feedback mismatch')
    raw=(run/'measurements.jsonl').read_bytes().splitlines(keepends=True)
    records=list(map(json.loads,raw))
    training=[line for line,r in zip(raw,records) if r['stage'] in ('train',*gens)]
    if raw[:len(training)]!=training or hashlib.sha256(b''.join(training)).hexdigest()!=freeze['training']:raise ValueError('Training changed')
    results={}
    gates={}
    count=0
    for stage in (*gens,'train',*SPLITS):
        screen=stage in rounds
        if stage=='train':finalists=shortlist(results)
        arms=['bare']+([stage+'.'+k for k in (*IDS,'joint')] if screen else finalists if stage=='train' else [winner])
        seeds=d['screen_seeds' if screen else 'train_seeds' if stage=='train' else 'test_seeds']
        ids=d['screen_ids'] if screen else [x['id'] for x in d[stage]]
        data=[r for r in records if r['stage']==stage]
        expected=set(product(ids,seeds,['v2']+arms))
        index={(r['instance_id'],r['seed'],r['profile']):r for r in data}
        if len(data)!=len(expected) or set(index)!=expected or records[count:count+len(data)]!=data:raise ValueError('Matrix '+stage)
        count+=len(data)
        for (i,seed,k),r in index.items():
            baseline=index[i,seed,'v2']
            if (baseline['effective_topology_sha256']!=r['effective_topology_sha256'] or
                 baseline['settings']!=r['settings'] or r['time_limit']!=d['screen_limit' if screen else 'limit']
                 or r['warm_start']['policy']!='off' or r['verification_errors'] or
                 (r['objective'] is not None and not r['feasible'])):raise ValueError('Control mismatch')
            if proven(baseline) and proven(r) and not same_quality(baseline,r):raise ValueError('Contradiction')
            route=choose_profile(source['selector'],baseline['features']) if k=='v2' else dict(**action(k,rounds),settings=baseline['settings'])
            if not same_route(route,r['selection']) or set(r.get('operator_stats',{}))!=set(route.get('operators',[])):raise ValueError('Wrong route')
            if k!='v2' and r['formulation']!='inventory':raise ValueError('Wrong formulation')
        metrics=results[stage]={k:summarize(data,k) for k in arms}
        if stage=='train':
            winner=pick(metrics,finalists)
            if winner!=freeze['winner'] or policy['evolution']!=action(winner,rounds):raise ValueError('Wrong winner')
        if stage in SPLITS:gates[stage]=passed(metrics[winner],d['gate'])
    if count!=len(records) or gates['validation']!=read_json(run/'validation.json')['passed']:raise ValueError('Stage mismatch')
    errors=sum(a['errors'] for r in records for a in r.get('operator_stats',{}).values())
    groups={}
    beta={}
    inputs={x['id']:x['params'] for x in items}
    for row in records:
        if row['profile']!='v2':continue
        costs=[1e6/c for rr in row['effective_topology']['capacity'] for c in rr if c>0]
        beta[row['instance_id']]=[round(min(costs),3),round(max(costs),3)]
    for stage in SPLITS:
        for arm in ['bare',winner]:
            for c in results[stage][arm]['cases']:
                if stage=='validation':continue
                name=c['id'].partition('-')[0]
                groups.setdefault(name,{}).setdefault(arm,[]).append(c)
    details=[]
    for name,x in groups.items():
        for k,cases in x.items():
            ratios=[c['ratio'] for c in cases if c['ratio'] is not None]
            details.append([name,k,len(cases),len(ratios),sum(x>1 for x in ratios),geometric_mean(ratios) if ratios else None])
    slices={}
    for stage in SPLITS[1:]:
        bare={c['id']:c for c in results[stage]['bare']['cases']}
        for c in results[stage][winner]['cases']:
            key=c['id']
            p=inputs[key]
            t=p['TopologyParams']
            for label in ('块数 '+str(p['InstanceParams']['num_chunks']),
                          'α < 200 μs' if t['latency_us']<200 else 'α ≥ 200 μs',
                          '最慢链路 β < 1000 μs/块' if beta[key][1]<1000 else '最慢链路 β ≥ 1000 μs/块'):
                slices.setdefault(label,[]).append((c,bare[key]))
    breakdown=[]
    for label,pairs in slices.items():
        complete=[(c,b) for c,b in pairs if c['ratio'] and b['ratio']]
        breakdown.append([label,len(pairs),len(complete),
            geometric_mean(c['ratio'] for c,b in complete) if complete else None,
            geometric_mean(b['seconds']/c['seconds'] for c,b in complete) if complete else None])
    return dict(integrity=True,eligible=all(gates.values()) and not errors,manifest=freeze['manifest'],gates=gates,beta=beta,slices=breakdown,
        measurements=count,optimal=sum(r['status']=='optimal' for r in records),infeasible=sum(r['status']=='infeasible' for r in records),
        timeouts=sum(r['status']=='timelimit' for r in records),errors=errors,groups=details),results

def export(run):
    state=read_json(run/'state.json')
    a,data=audit(run)
    winner=state['winner']
    def equal(v,w):
        if type(v)!=type(w):return False
        if isinstance(v,dict):return v.keys()==w.keys() and all(equal(v[k],w[k]) for k in v)
        if isinstance(v,list):return len(v)==len(w) and all(equal(x,y) for x,y in zip(v,w))
        if isinstance(v,float):return math.isclose(v,w,rel_tol=1e-13,abs_tol=1e-15)
        return v==w
    if not equal(a,state.get('audit')) or not equal(data,state['results']):raise ValueError('Presentation differs from evidence')
    labels={'seed':'初代初筛','mutant':'反馈后初筛','train':'训练复评','validation':'验证','configuration_test':'新配置测试','topology_test':'DGX2 留出测试'}
    fmt=lambda r:'—' if not r else f'{r:.3f}×'
    lines=['# TE-CCL 算子自主迭代实验','',f"冻结组合 `{winner}`。{'通过稳定性门槛' if a['eligible'] else '未通过稳定性门槛，保留 v2'}。共 {a['measurements']} 次正式测量，最优 {a['optimal']}，不可行 {a['infeasible']}，限时 {a['timeouts']}，回调错误 {a['errors']}。",
       '','速度比为 v2 端到端时间除以候选时间，按同一输入所有种子配对完成的耗时中位数计算，再对场景取几何平均。bare 仅使用库存 MILP。训练挑选有效算子方案。验证与测试同时运行 v2、bare 和冻结组合。强制分支诊断不参与这些测量。','',
       '| 集合 | 方案 | 完整场景 | 胜过 v2 | 速度比 | 最差场景 | 逐种子几何平均 |','|---|---|---:|---:|---:|---:|---|']
    details=[]
    for k,group in data.items():
        labels.setdefault(k,k+' 初筛')
        details+=['','## '+labels[k],'','| 场景 | 方案 | v2 秒 | 候选秒 | 速度比 | 有效种子数 | 状态 |','|---|---|---:|---:|---:|---:|---|']
        for arm,q in group.items():
            lines.append(f"| {labels[k]} | {arm} | {q['count']}/{len(q['cases'])} | {q['wins']} | {fmt(q['geo'])} | {fmt(q['worst'])} | {', '.join(map(fmt,q['seed_geos'].values()))} |")
            for c in q['cases']:
                details.append(f"| {c['id']} | {arm} | {c['base']:.4f} | {c['seconds']:.4f} | {fmt(c['ratio'])} | {c['effective']} | {', '.join(c['statuses'])} |")
    lines+=['','## 测试集按拓扑分组','','| 拓扑 | 方案 | 完成 / 总数 | 胜出 | 速度比 |','|---|---|---:|---:|---:|']
    for name,arm,n,done,wins,g in a['groups']:lines.append(f'| {name} | {arm} | {done}/{n} | {wins} | {fmt(g)} |')
    lines+=['','## 冻结组合按参数分组','','不同维度可重复包含同一输入。β 取链路实际吞吐量的倒数，按每块微秒数表示。这些描述性分组不能证明单参数的因果效应。','','| 分组 | 配对完成 | 相对 v2 | 相对纯 MILP |','|---|---:|---:|---:|']
    for label,n,count,g,delta in a['slices']:lines.append(f'| {label} | {count}/{n} | {fmt(g)} | {fmt(delta)} |')
    limited=[r for r in state['measurements'] if r['status']=='timelimit']
    if limited:
        lines+=['','## 未完成证明的场景','','以下计时不参加速度比，仍计为门槛失败。','','| 场景 | 方案 | 种子 | v2 状态 | v2 秒 | 候选秒 | 原始界 | 对偶界 | Gap |','|---|---|---:|---|---:|---:|---:|---:|---:|']
        for r in limited:
            v=next(x for x in state['measurements'] if x['stage']==r['stage'] and x['instance_id']==r['instance_id'] and x['profile']=='v2' and x['seed']==r['seed'])
            gap='—' if r['gap'] is None else f"{r['gap']:.3%}"
            lines.append(f"| {r['instance_id']} | {r['profile']} | {r['seed']} | {v['status']} | {v['pipeline_seconds']:.3f} | {r['pipeline_seconds']:.3f} | {r['primal_bound']} | {r['dual_bound']} | {gap} |")
    lines+=['','## 后端增量','','在同一场景比较 bare 和冻结组合。大于 1 表示算子额外加速。','','| 阶段 | 算子增量 | 实际动作 |','|---|---:|---:|']
    for k in ['train',*SPLITS]:
        z=data[k][winner]
        base={x['id']:x for x in data[k]['bare']['cases']}
        values=[base[x['id']]['seconds']/x['seconds'] for x in z['cases'] if x['ratio'] and base[x['id']]['ratio']]
        lines.append(f"| {labels[k]} | {fmt(geometric_mean(values) if values else None)} | {sum(v['actions'] for v in z['effects'].values())} |")
    lines+=['','[输入计划](plan.json) · [初代算法](seed.json) · [训练反馈](seed-feedback.json) · [变异算法](mutant.json) · [冻结](freeze.json) · [测量记录](measurements.jsonl) · [审计](audit.json)']
    for gen in state['rounds']:
        lines+=['','## '+labels[gen]+' 的训练反馈','','| 算子 | 界变更 | 推理 | 动作 | 拦截 | 错误 | 回调 ms | 相对纯 MILP |','|---|---:|---:|---:|---:|---:|---:|---:|']
        for k in IDS:
            v=state['signals'][gen][k]
            lines.append(f"| {k} | {v['events']} | {v['executions']} | {v['actions']} | {v['rejected']} | {v['errors']} | {v['callback_ms']} | {fmt(v['relative_to_inventory'])} |")
        pr=state['diagnostics'][gen]
        lines+=['',f"独立搜索诊断中，原生 {pr['native']['nodes']} 节点、{pr['native']['status']}，自定义 {pr['branch']['nodes']} 节点、{pr['branch']['status']}。已关闭对称、预求解、分离和启发式，时限 4 秒。"]
    if (run/'separation-diagnostic.json').exists():
        state['separation_check']=read_json(run/'separation-diagnostic.json')
        lines+=['','## 额外的分离器覆盖检查','','[逐例原始记录](separation-diagnostic.json)。仅检查回调和同质量证明，不计入正式速度比。','','| 代次 | 模型 | 推理 | 提交割 | 拦截 | 同质量证明 |','|---|---|---:|---:|---:|---:|']
        for gen in ('seed','mutant'):
            for form in ('reference','inventory'):
                group=[r for r in state['separation_check'] if r['generation']==gen and r['model']==form]
                total=lambda k:sum(r['stats'][k] for r in group)
                lines.append(f"| {gen} | {form} | {total('inferences')} | {total('actions')} | {total('rejected')} | {sum(r['same_quality'] for r in group)}/{len(group)} |")
    if (run/'deferred/audit.json').exists():
        state['deferred']=read_json(run/'deferred/state.json')
        lines+=['','[延迟加载复核](deferred/report.md) 使用新的输入，单列统计，不参与主实验的选择。']
    (run/'report.md').write_text('\n'.join(lines+details)+'\n',encoding='utf8')
    html=(ROOT/'evolution-dashboard.html').read_text(encoding='utf8')
    payload=json.dumps(state,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')
    (run/'dashboard.html').write_text(html.replace('beginLive()', 'render('+payload+')',1),encoding='utf8')
    latest=run.parent/'latest.js'
    if ('separation_check' in state or 'deferred' in state) and latest.exists():
        old=json.loads(latest.read_text(encoding='utf8').removeprefix('window.snapshot=').rstrip(';'))
        if old['id']==state['id']:
            tmp=latest.with_suffix('.view')
            tmp.write_text('window.snapshot='+payload+';',encoding='utf8')
            tmp.replace(latest)
    with ZipFile(run/'research.zip','w',ZIP_DEFLATED) as z:
        for n in ('dashboard.html','report.md','plan.json','seed.json','mutant.json','seed-feedback.json','mutant-feedback.json',
                  'seed-probe.json','mutant-probe.json','freeze.json','measurements.jsonl','audit.json','validation.json'):
            z.write(run/n,n)
        for name in ['manifest.json',*read_json(run/'bundle/manifest.json')['sha256']]:
            z.write(run/'bundle'/name,'bundle/'+name)
        for name in state['rounds']:
            if name not in ('seed','mutant'):
                for suffix in ('.json','-feedback.json','-probe.json'):z.write(run/(name+suffix),name+suffix)
        if 'separation_check' in state:z.write(run/'separation-diagnostic.json','separation-diagnostic.json')
        if 'deferred' in state:
            for file in ('plan.json','report.md','measurements.jsonl','audit.json','freeze.json'):
                z.write(run/'deferred'/file,'deferred/'+file)
            folder=run/'deferred/bundle'
            for name in ['manifest.json',*read_json(folder/'manifest.json')['sha256']]:
                z.write(folder/name,'deferred/bundle/'+name)
        z.write(ROOT/'examples/joint-mesh.json','example.json')

def finalize(t):
    a,data=audit(t.run)
    if t.state['results']!=data:raise ValueError('Result mismatch')
    write_json(t.run/'audit.json',a)
    t.state.update(audit=a,status='completed')
    t.event('已审计','通过稳定性门槛' if a['eligible'] else '保留 v2')
    export(t.run)

if __name__=='__main__':export(Path(sys.argv[1]))
