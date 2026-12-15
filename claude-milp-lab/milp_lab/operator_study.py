"""Joint TE-CCL operator experiment: train, freeze, and measure new inputs."""
import argparse
from pathlib import Path
import shutil
import statistics
import threading
from itertools import product

from .backend_tuning import instance, score, proven, same_quality
from .full_pipeline import ROOT, acquire_lock, now
from .joint_pipeline import Trial, accelerator, digest
from .operator_team import IDS
from .scip_selector import CATEGORICAL,NUMERIC,choose_profile,scenario_features
from .storage import read_json,write_json
from .transfer_artifact import seal_bundle

SOURCE=ROOT/'runs/joint/20261214-104331-872941'
SPLITS=('validation','configuration_test','topology_test')


def plan():
    # Each pair brackets a local region in actual slot capacity and alpha.
    specs=[
        ('Mesh',3,2,11,.94,1.13,167,746),
        ('Mesh',3,1,10,.72,1.17,17,88),
        ('Mesh',2,3,9,.81,1.16,145,785),
        ('Mesh',2,4,10,.42,.57,11,82),
        ('Mesh',3,2,10,1.34,1.73,16,92),
        ('DGX1',1,2,11,1.09,1.42,311,793),
        ('DGX1',1,1,9,1.13,1.43,19,211),
        ('DGX1',1,1,10,.62,.87,295,920),
        ('DGX1',1,2,9,1.55,1.87,22,213),
        ('NDv2',1,1,9,1.08,1.19,46,425),
        ('NDv2',1,1,10,.82,.95,610,942),
        ('NDv2',1,2,9,1.55,1.71,71,428)]
    d=dict(training=[],validation=[],configuration_test=[],topology_test=[],pairs=[],
           screen_seeds=[2],train_seeds=[61,73],test_seeds=[83,97],
           screen_limit=3,train_limit=5,test_limit=10)
    for i,(top,size,chunks,h,b0,b1,l0,l1) in enumerate(specs):
        ids=[]
        for split,tag,f,offset,chunk in [
            ('training','a',0,-1,.0625),('training','b',1,1,.0625),
            ('validation','v',.36,0,.062),('configuration_test','x',.69,0,.063)]:
            if tag=='v' and i not in (0,2,5,7,9,11):continue
            item=instance(f'{top}-{i:02}{tag}',top,size=size,chunks=chunks,epochs=h+offset,
                bandwidth=round(b0+f*(b1-b0),6),latency=round(l0+f*(l1-l0)))
            item['params']['TopologyParams']['chunk_size']=chunk
            d[split].append(item)
            if split=='training':ids.append(item['id'])
        d['pairs'].append(ids)
    d['configuration_test']+=[instance('Mesh-5chunks','Mesh',size=2,chunks=5,epochs=11,bandwidth=1.6,latency=183),
        instance('NDv2-chassis2','NDv2',size=2,chunks=1,epochs=10,bandwidth=1.19,latency=233)]
    d['topology_test']=[instance('DGX2-'+str(h),'DGX2',size=2,epochs=h,bandwidth=bw,latency=lat)
                        for h,bw,lat in [(6,1.24,319),(7,1.39,825),(8,1.12,199)]]
    d['screen_ids']=[d['training'][i]['id'] for i in (0,4,10,20)]
    return d


class Study(Trial):
    def __init__(self,run):
        self.run=run
        self.lock=threading.RLock()
        self.state=read_json(run/'state.json')
        self.design=plan()
        self.team=read_json(run/'team.json')
        self.rows=[]
        self.state.update(design=self.design,status='running',measurements=[],results={})

    def single(self,stage,items,seeds,limit,variant_fn):
        rows=[]
        for i,item in enumerate(items):
            self.state['batch']=[i+1,len(items)]
            rows+=self.measure(stage,[item],seeds,limit,variant_fn(item))
        return rows


def failed(r):
    return any(x['errors'] for x in r.get('operator_stats',{}).values())


def active(r):
    return bool(r['operator_stats']) and all(x['actions']>0 for x in r['operator_stats'].values())


def make_actions(pair):
    operators={k:[k] for k in IDS}
    operators.update(lead=pair,all=list(IDS),plain=[])
    return {f'{prefix}.{k}':dict(operators=ops,formulation=form)
            for prefix,form in [('ref','reference'),('milp','candidate')] for k,ops in operators.items()}


def screen_selection(rows,actions,limit):
    ranking={}
    for name,a in actions.items():
        group=[r for r in rows if r['profile']==name]
        if not group:raise ValueError('Missing screen arm')
        ranking[name]=dict(cost=score(group,limit),effective=sum(active(r) for r in group),
                           errors=sum(failed(r) for r in group),actions=sum(s['actions'] for r in group for s in r['operator_stats'].values()))
    eligible=sorted((n for n in ranking if ranking[n]['effective'] and not ranking[n]['errors']),
                    key=lambda n:ranking[n]['cost'])
    if not eligible:raise ValueError('No effective operator')
    top=eligible[0]
    other=next((n for n in eligible if actions[n]['operators']!=actions[top]['operators']),None)
    return ranking,[top]+([other] if other else [])


def fit(rows,d,actions,finalists,base):
    keys={(r['instance_id'],r['seed'],r['profile']):r for r in rows}
    expected=set(product([x['id'] for x in d['training']],d['train_seeds'],['v2']+finalists))
    if len(keys)!=len(rows) or set(keys)!=expected or any(r['stage']!='train' for r in rows):
        raise ValueError('Invalid operator training matrix')
    selector=dict(version=3,base=base,solver_version=base['solver_version'],enabled=True,certificates=[])
    for pair in d['pairs']:
        controls=[keys[x,s,'v2'] for x in pair for s in d['train_seeds']]
        vectors=[r['features'] for r in controls]
        v=vectors[0]
        if any(any(w[k]!=v[k] for k in CATEGORICAL+('discrete',)) for w in vectors):continue
        profiles={r['selection']['profile'] for r in controls}
        if len(profiles)!=1:continue
        eligible=[]
        for name in finalists:
            candidates=[keys[x,s,name] for x in pair for s in d['train_seeds']]
            if not all(b['status']=='optimal' and same_quality(a,b) and active(b) and not failed(b)
                       for a,b in zip(controls,candidates)):continue
            ratios=[a['pipeline_seconds']/b['pipeline_seconds'] for a,b in zip(controls,candidates)]
            gain=statistics.geometric_mean(ratios)
            if min(ratios)>=1.02 and gain>=1.10:eligible.append((gain,name))
        if eligible:
            gain,name=max(eligible)
            selector['certificates'].append(dict(name=name,**actions[name],discrete=v['discrete'],
                training_cases=pair,base_profile=next(iter(profiles)),gain=gain,
                semantics={k:v[k] for k in CATEGORICAL},box={k:[min(w[k] for w in vectors),max(w[k] for w in vectors)] for k in NUMERIC}))
    return selector


def paired(rows,arm):
    groups={}
    for row in rows:
        groups.setdefault(row['instance_id'],{}).setdefault(row['seed'],{})[row['profile']]=row
    cases=[]
    for key,seeds in groups.items():
        x=[a['v2'] for a in seeds.values()]
        y=[a[arm] for a in seeds.values()]
        complete=all(same_quality(a,b) for a,b in zip(x,y))
        median=lambda z:statistics.median(r['pipeline_seconds'] for r in z)
        cases.append(dict(id=key,base=median(x),seconds=median(y),ratio=median(x)/median(y) if complete else None,
                          route=y[0]['selection']['profile'],operators=y[0]['selection'].get('operators',[]),
                          statuses=[r['status'] for r in y],regression=any(proven(a) and not proven(b) for a,b in zip(x,y)),
                          errors=sum(failed(r) for r in y),effective=sum(active(r) for r in y)))
    ratios=[c['ratio'] for c in cases if c['ratio'] is not None]
    return dict(cases=cases,count=len(ratios),geo=statistics.geometric_mean(ratios) if ratios else None,
                enabled=sum(bool(c['operators']) for c in cases))


def passed(res,validation):
    return (all(c['ratio'] is not None and c['ratio']>=.8 and not c['regression'] and not c['errors'] for c in res['cases'])
            and (not validation or (res['enabled']>=1 and res['geo']>=1.03)))


def execute(t):
    run=t.run
    d=t.design
    write_json(run/'plan.json',d)
    proposals=read_json(run/'programs.json')
    if not read_json(run/'agents/review/response.json')['approve']:raise ValueError('Review required')
    if digest(SOURCE/'bundle/manifest.json')!=read_json(SOURCE/'audit.json')['manifest']:raise ValueError('Invalid v2')
    prior=accelerator(SOURCE/'bundle')
    base=prior.policy['selector']
    bundle=run/'bundle'
    shutil.copytree(SOURCE/'bundle',bundle,ignore=shutil.ignore_patterns('__pycache__'))
    for filename in ('teccl_plugins.py','operator_dsl.py','scip_selector.py','transfer_runtime.py'):
        shutil.copyfile(ROOT/'milp_lab'/filename,bundle/('solve.py' if filename=='transfer_runtime.py' else filename))
    policy=read_json(bundle/'policy.json')
    policy.update(programs=proposals['programs'],selector=dict(version=3,base=base,enabled=True,
                  certificates=[],solver_version=base['solver_version']),selection='TE-CCL operator trial')
    write_json(bundle/'policy.json',policy)
    seal_bundle(bundle)
    engine=accelerator(bundle)
    if not engine.selector_version_ok:raise ValueError('SCIP version changed')
    actions=make_actions(proposals['pair'])

    def variants(item,names):
        p=item['params']
        decision=choose_profile(base,scenario_features(engine.module.describe(p),p))
        return {key:(engine,dict(profile=key,**actions[key],settings=decision['settings'])) for key in names}

    screening=[x for x in d['training'] if x['id'] in d['screen_ids']]
    rows=t.single('screen',screening,d['screen_seeds'],d['screen_limit'],lambda x:variants(x,actions))
    ranking,finalists=screen_selection(rows,actions,d['screen_limit'])
    t.state.update(ranking=ranking,finalists=finalists)
    t.event('入围',' / '.join(finalists))
    train=t.single('train',d['training'],d['train_seeds'],d['train_limit'],
                   lambda item:{'v2':(engine,None),**variants(item,finalists)})
    policy['selector']=fit(train,d,actions,finalists,base)
    # A fixed challenger remains measurable even if no region passes the admission gate.
    challenger=min(finalists,key=lambda name:score([r for r in train if r['profile']==name],d['train_limit']))
    t.state['results']['train']={k:paired(train,k) for k in finalists}
    t.state.update(challenger=challenger,certificates=policy['selector']['certificates'])
    write_json(bundle/'policy.json',policy)
    seal_bundle(bundle)
    frozen=accelerator(bundle)
    freeze=dict(time=now(),manifest=digest(bundle/'manifest.json'),plan=digest(run/'plan.json'),
                programs=digest(run/'programs.json'),challenger=challenger,finalists=finalists,
                training=digest(run/'measurements.jsonl'))
    write_json(run/'freeze.json',freeze)
    t.state['freeze']=freeze
    t.event('冻结',challenger+' / '+str(len(policy['selector']['certificates']))+' 个可用区域')
    gates={}
    for split in SPLITS:
        def held(item):
            return {'v2':(prior,None),'adaptive':(frozen,None),'forced':variants(item,[challenger])[challenger]}
        rows=t.single(split,d[split],d['test_seeds'],d['test_limit'],held)
        t.state['results'][split]={k:paired(rows,k) for k in ('forced','adaptive')}
        gates[split]=passed(t.state['results'][split]['adaptive'],split=='validation')
        t.state['gates']=gates.copy()
        t.event(split,'通过' if gates[split] else '未过效果门槛')
        if split=='validation':write_json(run/'validation.json',dict(time=now(),passed=gates[split]))
    from .operator_report import finalize
    finalize(t)


def main(run):
    if read_json(run/'state.json')['status']!='designed':raise ValueError('Use an approved unused design')
    acquire_lock(ROOT/'runs/joint.lock')
    try:
        t=Study(run)
        try:execute(t)
        except BaseException as exc:
            t.state['status']='failed'
            t.event('实验中断',str(exc)[:260])
            raise
    finally:(ROOT/'runs/joint.lock').unlink(missing_ok=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('run',type=Path)
    main(parser.parse_args().run)
