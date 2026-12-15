"""Independent frozen follow-up. Do not select on the original validation or test examples."""
from pathlib import Path
from itertools import product
from statistics import geometric_mean
import sys,json,shutil,threading
from .evolution_study import (ROOT,SOURCE,summarize,instance,read_json,write_json,digest,
                                acquire_lock,seal_bundle,accelerator,passed,now,SPLITS,proven)
from .joint_pipeline import Trial,same_route
from .full_pipeline import replace_snapshot
from .backend_tuning import same_quality
from .evolution_report import export
from .scip_selector import choose_profile

ARM='deferred'
def design():
    specs={
      'validation':[('Mesh',3,1,11,1.115,199),('Mesh',2,3,10,.924,69),('DGX1',1,2,10,1.26,463),('NDv2',1,1,10,.915,337)],
      'configuration_test':[('Mesh',3,1,10,.869,232),('Mesh',3,2,12,1.396,101),
         ('Mesh',2,3,10,.776,94),('Mesh',2,4,11,1.364,292),('Mesh',2,5,12,1.66,186),
         ('DGX1',1,1,9,.845,585),('DGX1',1,2,11,1.284,265),('DGX1',1,1,10,1.533,120),
         ('NDv2',1,1,9,.811,453),('NDv2',1,2,10,1.647,116),('NDv2',1,1,11,1.296,892)],
      'topology_test':[('DGX2',2,1,6,1.28,250),('DGX2',2,1,7,1.31,819),('DGX2',2,1,8,1.21,111)]}
    d=dict(seeds=[173,179,181],limit=9,gate=dict(min_geo=1.05,min_ratio=.8,min_wins=.7,min_seed_geo=1.,no_missing=True))
    for k,params in specs.items():
        d[k]=[]
        for i,(name,n,c,h,bw,l) in enumerate(params):
            x=instance(f'{name}-{k}-{i}',name,size=n,chunks=c,epochs=h,bandwidth=bw,latency=l)
            x['params']['TopologyParams']['chunk_size']=round(.06119+i*.00029,6)
            d[k].append(x)
    return d

class Check(Trial):
    def save(self):
        self.state['updated']=now()
        write_json(self.run/'state.json',self.state)
        temp=self.run/'progress.tmp'
        temp.write_text('window.deferred='+json.dumps(self.state,ensure_ascii=True,allow_nan=False)+';',encoding='utf8')
        replace_snapshot(temp,self.run/'progress.js')

def install(parent):
    run=parent/'deferred'
    run.mkdir()
    d=design()
    write_json(run/'plan.json',d)
    freeze=read_json(parent/'freeze.json')
    source=parent/'bundle'
    if digest(source/'manifest.json')!=freeze['manifest']:raise ValueError('Parent changed')
    accelerator(source)
    path=run/'bundle'
    shutil.copytree(source,path,ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile(ROOT/'milp_lab/transfer_runtime.py',path/'solve.py')
    with (path/'compact_inventory.py').open('a',encoding='utf8') as f:
        f.write('\n'+(ROOT/'milp_lab/deferred_callbacks.py').read_text(encoding='utf8'))
    policy=read_json(path/'policy.json')
    policy['evolution']=dict(profile=ARM,formulation='inventory',deferred=True,generation='mutant',operators=['sepa','branch'])
    write_json(path/'policy.json',policy)
    seal_bundle(path)
    write_json(run/'freeze.json',dict(time=now(),plan=digest(run/'plan.json'),parent=freeze['manifest'],manifest=digest(path/'manifest.json')))
    return run

def evaluate(run):
    d=read_json(run/'plan.json')
    prior=accelerator(SOURCE/'bundle')
    engine=accelerator(run/'bundle')
    if not engine.selector_version_ok:raise ValueError('Wrong solver')
    t=Check.__new__(Check)
    t.run=run
    t.state=dict(design=d,events=[],rounds={},results={},measurements=[],gates={},status='running')
    t.rows=[]
    t.lock=threading.RLock()
    for stage in SPLITS:
        rows=[]
        for i,item in enumerate(d[stage]):
            t.state['batch']=[i+1,len(d[stage])]
            p=item['params']
            from .scip_selector import scenario_features
            settings=choose_profile(prior.policy['selector'],scenario_features(prior.module.describe(p),p))['settings']
            arms={'v2':(prior,None),'bare':(engine,dict(profile='bare',formulation='inventory',settings=settings,operators=[])),ARM:(engine,None)}
            rows+=t.measure(stage,[item],d['seeds'],d['limit'],arms)
        metrics={k:summarize(rows,k) for k in ['bare',ARM]}
        t.state['results'][stage]=metrics
        t.state['gates'][stage]=passed(metrics[ARM],d['gate'])
        t.event('独立验证',stage+' '+str(t.state['gates'][stage]))
    finalize(run)

def finalize(run):
    state=read_json(run/'state.json')
    d=read_json(run/'plan.json')
    freeze=read_json(run/'freeze.json')
    b=run/'bundle'
    if digest(b/'manifest.json')!=freeze['manifest'] or digest(run/'plan.json')!=freeze['plan']:raise ValueError('Freeze mismatch')
    if digest(run.parent/'bundle/manifest.json')!=freeze['parent']:raise ValueError('Parent mismatch')
    for name,h in read_json(b/'manifest.json')['sha256'].items():
        if digest(b/name)!=h:raise ValueError('Modified component')
    policy=read_json(b/'policy.json')
    if policy['generations']['mutant']!=read_json(run.parent/'mutant.json')['programs']:raise ValueError('Agent code mismatch')
    old=read_json(run.parent/'plan.json')
    key=lambda i:json.dumps(i['params'],sort_keys=True)
    cases=[key(i) for k in SPLITS for i in d[k]]
    if len(cases)!=len(set(cases)) or set(cases)&{key(i) for k in ('train',*SPLITS) for i in old[k]}:raise ValueError('Case overlap')
    records=[json.loads(x) for x in (run/'measurements.jsonl').read_bytes().splitlines()]
    gates={}
    table=[]
    count=0
    for stage in SPLITS:
        rows=[r for r in records if r['stage']==stage]
        lookup={(r['instance_id'],r['seed'],r['profile']):r for r in rows}
        expected=set(product([i['id'] for i in d[stage]],d['seeds'],['v2','bare',ARM]))
        if set(lookup)!=expected or len(rows)!=len(expected):raise ValueError('Incomplete stage')
        count+=len(rows)
        for (i,seed,k),r in lookup.items():
            x=lookup[i,seed,'v2']
            if (r['effective_topology_sha256']!=x['effective_topology_sha256'] or r['settings']!=x['settings']
                or r['time_limit']!=d['limit'] or r['warm_start']['policy']!='off' or r['verification_errors']
                or (r['objective'] is not None and not r['feasible'])):raise ValueError('Control mismatch')
            if k=='v2' and not same_route(choose_profile(policy['selector'],r['features']),r['selection']):raise ValueError('Wrong v2')
            if k!='v2' and r['formulation']!='inventory':raise ValueError('Wrong formulation')
            if set(r.get('operator_stats',{}))!=({'sepa','branch'} if k==ARM else set()):raise ValueError('Plugin mismatch')
            if k==ARM and r['selection']!={**policy['evolution'],'settings':x['settings']}:raise ValueError('Wrong route')
            if proven(x) and proven(r) and not same_quality(x,r):raise ValueError('Proof conflict')
        metrics={k:summarize(rows,k) for k in ('bare',ARM)}
        gates[stage]=passed(metrics[ARM],d['gate'])
        state['results'][stage]=metrics
        for k,q in metrics.items():table.append((stage,k,q))
    if count!=len(records) or gates!=state['gates']:raise ValueError('Replay mismatch')
    errors=sum(x['errors']+x['rejected'] for r in records for x in r.get('operator_stats',{}).values())
    audit=dict(integrity=True,eligible=all(gates.values()) and not errors,gates=gates,manifest=freeze['manifest'],
      measurements=len(records),errors=errors,optimal=sum(x['status']=='optimal' for x in records),
      infeasible=sum(x['status']=='infeasible' for x in records),timeouts=sum(x['status']=='timelimit' for x in records))
    write_json(run/'audit.json',audit)
    state.update(audit=audit,status='completed',updated=now())
    t=Check.__new__(Check)
    t.state=state
    t.run=run
    t.save()
    ratio=lambda r:f'{r:.3f}×' if r else '—'
    lines=['# 延迟加载复核','',f"使用第二代 Separator 与 Branching Rule，按 SCIP 请求编译。关闭额外传播器。18 个独立输入，{count} 次测量。{'通过全部稳定性门槛' if audit['eligible'] else '未达全部稳定性门槛'}。不改动主实验冻结结果。",
           '','| 集合 | 组别 | 胜出 / 总数 | 相对 v2 | 最差 | 逐种子 | 有效动作 |','|---|---|---:|---:|---:|---|---:|']
    detail=['','| 场景 | 组别 | v2 秒 | 实验秒 | 速度比 | 状态 |','|---|---|---:|---:|---:|---|']
    for k,arm,q in table:
        lines.append(f"| {k} | {arm} | {q['wins']}/{len(q['cases'])} | {ratio(q['geo'])} | {ratio(q['worst'])} | {', '.join(map(ratio,q['seed_geos'].values()))} | {sum(a['actions'] for a in q['effects'].values())} |")
        for c in q['cases']:detail.append(f"| {c['id']} | {arm} | {c['base']:.4f} | {c['seconds']:.4f} | {ratio(c['ratio'])} | {', '.join(c['statuses'])} |")
    testcases=[c for k in SPLITS[1:] for c in state['results'][k][ARM]['cases']]
    lines+=['','## 测试速度比的构成','','验证集不进入下表。同质量证明包括双方均证明不可行的场景。单独列出仅双方最优的结果，以便判断实际可行调度任务的收益。','','| 范围 | 同质量 | 速度比 | 仅最优 | 仅最优速度比 |','|---|---:|---:|---:|---:|']
    for name,subset in [('所有测试',testcases),('DGX2',state['results']['topology_test'][ARM]['cases'])]:
        full=[c['ratio'] for c in subset if c['ratio']]
        opt=[c['ratio'] for c in subset if c['ratio'] and set(c['statuses'])=={'optimal'}]
        lines.append(f"| {name} | {len(full)} | {ratio(geometric_mean(full) if full else None)} | {len(opt)} | {ratio(geometric_mean(opt) if opt else None)} |")
    lines+=['','此批没有测试双机箱 NDv2。该配置在主实验中有超时记录，默认外层入口保留 v2。']
    (run/'report.md').write_text('\n'.join(lines+detail)+'\n',encoding='utf8')
    export(run.parent)

if __name__=='__main__':
    parent=Path(sys.argv[1])
    if '--audit' in sys.argv:finalize(parent/'deferred')
    else:
        lock=ROOT/'runs/joint.lock'
        acquire_lock(lock)
        try:evaluate(install(parent))
        finally:lock.unlink(missing_ok=True)
