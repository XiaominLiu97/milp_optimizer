"""A second, disjoint experiment: compile earliest fixed flows and prefix cuts."""
import sys,shutil,threading
from pathlib import Path
from .operator_study import (ROOT,Trial,instance,read_json,write_json,seal_bundle,SOURCE,score,paired,
    accelerator,digest,choose_profile,scenario_features,now,acquire_lock)

def plan():
    data={}
    specs={
        'train':[(2,2,9,.76,147),(2,3,10,.88,41),(2,4,11,1.42,421),(2,5,12,1.63,111),
                 (3,1,9,.93,208),(3,1,10,1.27,54),(3,2,11,1.41,231),(3,2,12,1.73,74)],
        'validation':[(2,3,10,.91,254),(2,4,11,1.63,55),(3,1,10,1.12,186),(3,2,11,1.39,94)],
        'configuration_test':[(2,1,8,.49,91),(2,2,10,1.22,524),(2,4,12,.87,236),(2,5,13,1.49,81),
                              (3,1,9,.82,146),(3,2,12,1.67,409)],
        'topology_test':[(1,1,9,.74,107),(1,2,10,1.18,451),(1,2,11,1.52,164),(1,1,12,1.41,801)]}
    for stage,items in specs.items():
        data[stage]=[]
        for k,(size,ch,h,b,l) in enumerate(items):
            top='DGX1' if size==1 else 'Mesh'
            item=instance(f'{top}-{stage}-{k}',top,size=size,chunks=ch,epochs=h,bandwidth=b,latency=l)
            item['params']['TopologyParams']['chunk_size']=.0615+.0001*k
            data[stage].append(item)
    return data

class Project(Trial):
    def save(self):
        self.state['updated']=now()
        write_json(self.run/'state.json',self.state)
        import json
        js=self.run/'progress.js'
        temp=js.with_suffix('.tmp')
        temp.write_text('window.projection='+json.dumps(self.state,ensure_ascii=True,allow_nan=False)+';',encoding='utf8')
        temp.replace(js)

def execute(parent):
    d=plan()
    run=parent/'projection'
    t=Project.__new__(Project)
    t.run=run
    t.lock=threading.RLock()
    t.rows=[]
    t.state=dict(events=[],status='running',measurements=[],results={},design=d)
    run.mkdir()
    audit=read_json(parent/'audit.json')
    if digest(parent/'bundle/manifest.json')!=audit['manifest'] or not audit['integrity']:raise ValueError('Parent mismatch')
    prior=accelerator(SOURCE/'bundle')
    bundle=run/'bundle'
    shutil.copytree(parent/'bundle',bundle,ignore=shutil.ignore_patterns('__pycache__'))
    for name,out in [('arrival_projection.py','arrival_projection.py'),('transfer_runtime.py','solve.py')]:
        shutil.copyfile(ROOT/'milp_lab'/name,bundle/out)
    policy=read_json(bundle/'policy.json')
    policy['selector']=prior.policy['selector']
    write_json(bundle/'policy.json',policy)
    seal_bundle(bundle)
    candidate=accelerator(bundle)
    if not candidate.selector_version_ok:raise ValueError('SCIP version mismatch')
    write_json(run/'plan.json',dict(items=d,train_seeds=[107,109],test_seeds=[113,127],limit=8,
        gate='each validation and test split >=1.05 geometric, worst >=0.80, no missing proof, no callback errors'))
    gates={}
    arms=['arrival','arrival.heur']
    for stage,items in d.items():
        rows=[]
        for item in items:
            p=item['params']
            settings=choose_profile(prior.policy['selector'],scenario_features(prior.module.describe(p),p))['settings']
            variants={'v2':(prior,None)}
            for k in arms:
                variants[k]=(candidate,dict(profile=k,formulation='arrival',settings=settings,operators=['heur'] if k.endswith('heur') else []))
            rows+=t.measure(stage,[item],[107,109] if stage=='train' else [113,127],8,variants)
        t.state['results'][stage]={k:paired(rows,k) for k in arms}
        if stage=='train':
            champion=min(arms,key=lambda k:score([r for r in rows if r['profile']==k],8))
            policy['arrival_policy']=champion
            t.state['champion']=champion
            write_json(bundle/'policy.json',policy)
            seal_bundle(bundle)
            write_json(run/'freeze.json',dict(champion=champion,manifest=digest(bundle/'manifest.json'),
               training=digest(run/'measurements.jsonl'),plan=digest(run/'plan.json'),time=now()))
            candidate=accelerator(bundle)
            t.event('冻结投影组合',champion)
        else:
            result=t.state['results'][stage][champion]
            gates[stage]=bool(result['count']==len(items) and result['geo']>=1.05 and
                all(c['ratio']>=.8 and not c['errors'] for c in result['cases']))
            t.event(stage,str(gates[stage]))
    t.state.update(gates=gates,status='measured')
    t.event('完成投影复评',champion)
    from .projection_report import finalize
    finalize(run)

if __name__=='__main__':
    acquire_lock(ROOT/'runs/joint.lock')
    try:execute(Path(sys.argv[1]))
    finally:(ROOT/'runs/joint.lock').unlink(missing_ok=True)
