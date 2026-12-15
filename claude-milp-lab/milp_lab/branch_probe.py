"""Post-freeze mechanism probe. Never used to train, select or release."""
from .hard_study import accelerator,records,proven,same_quality,control,metrics,digest
import json,random

def selected(protocol):
    return [x for items in protocol['splits'].values() for x in items if x['tree']]

def summarize(run,protocol):
    rows=records(run/'branch-probe.jsonl')
    items=selected(protocol)
    expected={(x['id'],k) for x in items for k in ('fixed','first','second')}
    if len(rows)!=len(expected):raise ValueError('Missing probe rows')
    cases=[]
    for item in items:
        block=[r for r in rows if r['instance_id']==item['id']]
        ref=next(r for r in block if r['profile']=='fixed')
        for r in block:
            key=r['profile']
            expected.remove((r['instance_id'],key))
            if (r['effective_topology_sha256']!=item['fingerprint'] or r['settings']!=ref['settings']
                or r['formulation']!='inventory' or r['seed']!=997 or r['time_limit']!=8
                or r['warm_start']['policy']!='off' or r['selection']['generation']!=('first' if key=='fixed' else key)
                or r['selection']['operators']!=([] if key=='fixed' else ['branch']) or r['verification_errors']
                or r['objective'] is not None and not r['feasible'] or r['status'] not in ('optimal','infeasible','timelimit')):
                raise ValueError('Invalid branch probe')
            if proven(r) and any(proven(y) and not same_quality(y,r) for y in block):raise ValueError('Conflicting probe result')
        cases.append(dict(id=item['id'],rows={r['profile']:dict(nodes=r['nodes'],status=r['status'],
            actions=r['operator_stats'].get('branch',{}).get('actions',0),gap=r['gap'],time=r['pipeline_seconds']) for r in block}))
    return dict(results=metrics(rows),cases=cases,sha256=digest(run/'branch-probe.jsonl')) if items else None

def probe(t):
    d=t.state['design']
    items=selected(d)
    if not items:return
    f=t.run/'branch-probe.jsonl'
    done={(r['instance_id'],r['profile']) for r in records(f)}
    engine=accelerator(t.run/'engine')
    t.event('分支专项诊断','复筛有搜索树的配置，独立记录，不参与选优')
    for x in items:
        order=['fixed','first','second']
        random.Random(x['id']+'-probe').shuffle(order)
        p=x['params']
        for k in order:
            if (x['id'],k) in done:continue
            decision=dict(profile=k,generation='first' if k=='fixed' else k,
                operators=[] if k=='fixed' else ['branch'],formulation='inventory',settings=control(engine,p))
            r,_=engine.solve(p,8,997,warm_start='off',experiment=decision)
            for name in ('schedule','effective_topology','features'):r.pop(name,None)
            r.update(stage='probe',instance_id=x['id'],profile=k,time_limit=8)
            with f.open('a',encoding='utf8') as out:print(json.dumps(r,allow_nan=False),file=out)
            done.add((x['id'],k))
            t.state['progress']=dict(stage='probe',item=x['id'],profile=k,done=len(done),total=len(items)*3,seed=997)
            t.save()
    t.state['probe']=summarize(t.run,d)
    t.event('分支专项诊断','完成')
