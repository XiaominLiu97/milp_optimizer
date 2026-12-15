"""Train-only code evolution. Every selection is complete before validation and tests."""
from pathlib import Path
import shutil
from .operator_study import (ROOT,SOURCE,instance,accelerator,read_json,write_json,seal_bundle,
        digest,acquire_lock,paired,choose_profile,scenario_features,proven,now)
from .evolution_team import generate,IDS,restore
from .worker import load_module

SPLITS=['validation','configuration_test','topology_test']
def generation_names(n):
    return ['seed','mutant']+['gen'+str(i) for i in range(3,n+1)]

def plan(generations=2):
    specs=[
     ('Mesh',3,2,11,1.04,180),('Mesh',3,1,10,.85,247),('DGX1',1,2,10,1.11,390),
     ('NDv2',1,1,10,1.15,330),('Mesh',2,3,10,.86,83),('Mesh',2,4,12,1.33,230),
     ('Mesh',3,1,9,1.40,52),('Mesh',3,2,12,1.56,68),('DGX1',1,1,9,.78,748),
     ('DGX1',1,1,11,1.42,189),('NDv2',1,2,10,1.44,530),('NDv2',1,1,9,.78,220)]
    d=dict(train=[],validation=[],configuration_test=[],topology_test=[],generations=generation_names(generations),screen_size=4,screen_seeds=[139],
           train_seeds=[149,151],test_seeds=[157,163,167],limit=9,screen_limit=5,
           gate=dict(min_geo=1.05,min_ratio=.8,min_wins=.7,min_seed_geo=1.,no_missing=True))
    for i,(top,n,c,h,w,l) in enumerate(specs):
        for split,tag,offset in [('train','a',0),('train','b',1),('validation','v',2),('configuration_test','x',3)]:
            if tag=='v' and i not in (0,1,2,4,9,10):continue
            item=instance(f'{top}-{i:02}{tag}',top,size=n,chunks=c,epochs=h+[0,1,0,1][offset],
                          bandwidth=round(w+[0,.162,.064,-.055][offset],4),latency=l+[0,37,16,109][offset])
            item['params']['TopologyParams']['chunk_size']=[.06081,.06452,.06236,.06373][offset]
            d[split].append(item)
    d['screen_ids']=[d['train'][i]['id'] for i in (0,2,4,6)]
    d['configuration_test'].extend([
        instance('Mesh-extra5','Mesh',size=2,chunks=5,epochs=13,bandwidth=1.52,latency=266),
        instance('Mesh-slow','Mesh',size=2,chunks=4,epochs=10,bandwidth=.46,latency=721),
        instance('NDv2-expand','NDv2',size=2,chunks=1,epochs=10,bandwidth=1.21,latency=246)])
    for h,bw,lat in [(6,1.29,336),(7,1.34,816),(8,1.17,206)]:
        d['topology_test'].append(instance('DGX2-h'+str(h),'DGX2',size=2,epochs=h,bandwidth=bw,latency=lat))
    return d

def bundle(t,generations,path,policy_choice=None):
    if digest(SOURCE/'bundle/manifest.json')!=read_json(SOURCE/'audit.json')['manifest']:raise ValueError('Changed v2')
    shutil.copytree(SOURCE/'bundle',path,ignore=shutil.ignore_patterns('__pycache__'))
    for name in ['transfer_runtime','compact_inventory','evolution_callbacks','evolution_kernel','teccl_plugins','operator_dsl']:
        shutil.copyfile(ROOT/'milp_lab'/(name+'.py'),path/('solve.py' if name=='transfer_runtime' else name+'.py'))
    policy=read_json(path/'policy.json')
    policy.update(generations={g:t.state['rounds'][g]['programs'] for g in generations},evolution=policy_choice)
    write_json(path/'policy.json',policy)
    seal_bundle(path)
    engine=accelerator(path)
    if not engine.selector_version_ok:raise ValueError('SCIP version mismatch')
    return engine

def action(key,rounds):
    base=dict(profile=key,formulation='inventory',operators=[])
    if key=='bare':return base
    gen,k=key.split('.')
    base.update(generation=gen,operators=rounds[gen]['combo'] if k=='joint' else [k])
    return base

def measure(t,stage,items,seeds,limit,prior,engine,arms,deploy=False):
    rows=[]
    for i,item in enumerate(items):
        p=item['params']
        t.state['batch']=[i+1,len(items)]
        settings=choose_profile(prior.policy['selector'],scenario_features(prior.module.describe(p),p))['settings']
        variants={'v2':(prior,None)}
        for k in arms:
            a=action(k,t.state['rounds'])
            variants[k]=(engine,None if deploy and k!='bare' else dict(**a,settings=settings))
        rows+=t.measure(stage,[item],seeds,limit,variants)
    return rows

def diagnostic(t,path,gen):
    # Explicitly separate difficult search diagnostic. Never feeds the performance estimator.
    from pyscipopt import SCIP_PARAMSETTING
    callbacks=load_module(path/'evolution_callbacks.py')
    prior=accelerator(SOURCE/'bundle')
    p=instance('probe','Mesh',size=3,chunks=1,epochs=10,bandwidth=.945,latency=193)['params']
    probe={}
    for arm in ('native','branch'):
        m=prior.module.build_model(p)
        m.hideOutput()
        m.setParam('limits/time',4.)
        m.setParam('misc/usesymmetry',0)
        m.setPresolve(SCIP_PARAMSETTING.OFF)
        m.setSeparating(SCIP_PARAMSETTING.OFF)
        m.setHeuristics(SCIP_PARAMSETTING.OFF)
        stats=callbacks.install(m,p,prior.module.describe(p),t.state['rounds'][gen]['programs'],['branch'] if arm=='branch' else [])
        m.optimize()
        probe[arm]=dict(nodes=m.getNNodes(),seconds=m.getSolvingTime(),status=str(m.getStatus()),
                        objective=m.getObjVal() if m.getNSols() else None,stats=stats)
        m.freeProb()
    if all(v['status']=='optimal' for v in probe.values()) and abs(probe['native']['objective']-probe['branch']['objective'])>1e-5:
        raise ValueError('Conflicting diagnostic proofs')
    write_json(t.run/(gen+'-probe.json'),dict(params=p,results=probe))
    return probe

def summarize(rows,arm):
    q=paired(rows,arm)
    q['seed_geos']={}
    for seed in sorted({x['seed'] for x in rows}):
        sub=paired([x for x in rows if x['seed']==seed],arm)
        q['seed_geos'][str(seed)]=sub['geo']
    q['wins']=sum((c['ratio'] or 0)>1 for c in q['cases'])
    q['worst']=min(c['ratio'] or 0 for c in q['cases'])
    q['effects']={}
    for r in rows:
        if r['profile']!=arm:continue
        for k,a in r.get('operator_stats',{}).items():
            v=q['effects'].setdefault(k,{})
            for key in ('events','calls','inferences','actions','seconds','errors','rejected'):
                v[key]=v.get(key,0)+a.get(key,0)
    return q

def passed(q,gate):
    return bool(q['count']==len(q['cases']) and not any(c['errors'] for c in q['cases']) and
        q['geo']>=gate['min_geo'] and q['worst']>=gate['min_ratio'] and q['wins']>=gate['min_wins']*q['count']
        and min(q['seed_geos'].values())>=gate['min_seed_geo'])

def screen(t,g,prior,d):
    path=t.run/(g+'-sandbox')
    engine=bundle(t,[g],path)
    arms=['bare']+[g+'.'+k for k in (*IDS,'joint')]
    rows=measure(t,g,[i for i in d['train'] if i['id'] in d['screen_ids']],d['screen_seeds'],d['screen_limit'],prior,engine,arms)
    data={k:summarize(rows,k) for k in arms}
    t.state['results'][g]=data
    probe=diagnostic(t,path,g)
    t.state.setdefault('diagnostics',{})[g]=probe
    signals={}
    for k in IDS:
        q=data[g+'.'+k]
        a=q['effects'][k]
        signals[k]=dict(relative_to_inventory=round(q['geo']/data['bare']['geo'],3) if q['geo'] and data['bare']['geo'] else None,
                        events=a['events'],executions=a['inferences'],actions=a['actions'],errors=a['errors'],rejected=a['rejected'],
                        callback_ms=round(1000*a['seconds'],1))
    signals['branch_probe']=dict(relative_nodes=round(probe['branch']['nodes']/max(1,probe['native']['nodes']),3),
             both_proven=all(x['status']=='optimal' for x in probe.values()),actions=probe['branch']['stats']['branch']['actions'],
             errors=probe['branch']['stats']['branch']['errors'])
    t.state.setdefault('signals',{})[g]=signals
    write_json(t.run/(g+'-feedback.json'),signals)
    t.state['status']=g+'_measured'
    t.event('训练反馈',g)
    return signals

def shortlist(data):
    # Prefer demonstrated decisions. A silent hook never earns an operator win.
    pool=[]
    for gen in data:
        if gen=='train' or gen in SPLITS:continue
        for k,q in data[gen].items():
            if k=='bare' or q['count']<len(q['cases']) or any(c['errors'] for c in q['cases']):continue
            if any(v['rejected'] for v in q['effects'].values()):continue
            acts=sum(v['actions'] for v in q['effects'].values())
            runs=sum(v['inferences'] for v in q['effects'].values())
            pool.append((int(acts>0),int(runs>0),q['geo']/data[gen]['bare']['geo'],k))
    choices=sorted(pool,reverse=True)
    if not choices:raise ValueError('All active candidates failed')
    return [choices[0][-1]]+[x[-1] for x in choices if x[-1].split('.')[0]!=choices[0][-1].split('.')[0]][:1]

def pick(metrics,finalists):
    eligible=[k for k in finalists if metrics[k]['count']==len(metrics[k]['cases']) and not any(c['errors'] for c in metrics[k]['cases'])]
    if not eligible:raise ValueError('No valid operator combination')
    return max(eligible,key=lambda k:metrics[k]['geo'])

def finish(t,d,prior):
    run=t.run
    data=t.state['results']
    finalists=shortlist(data)
    t.state['finalists']=finalists
    t.event('跨代复评',' + '.join(finalists))
    generations=d.get('generations',['seed','mutant'])
    engine=bundle(t,generations,run/'refine')
    arms=['bare',*finalists]
    rows=measure(t,'train',d['train'],d['train_seeds'],d['limit'],prior,engine,arms)
    data['train']={k:summarize(rows,k) for k in arms}
    winner=pick(data['train'],finalists)
    t.state['winner']=winner
    decision=action(winner,t.state['rounds'])
    prod=bundle(t,generations,run/'bundle',decision)
    freeze=dict(winner=winner,time=now(),plan=digest(run/'plan.json'),source=digest(SOURCE/'bundle/manifest.json'),
        training=digest(run/'measurements.jsonl'),manifest=digest(run/'bundle/manifest.json'),
        programs={g:digest(run/(g+'.json')) for g in generations})
    write_json(run/'freeze.json',freeze)
    t.state['freeze']=freeze
    t.state['status']='frozen'
    t.event('冻结',winner)
    gates={}
    for stage in SPLITS:
        rows=measure(t,stage,d[stage],d['test_seeds'],d['limit'],prior,prod,['bare',winner],True)
        data[stage]={k:summarize(rows,k) for k in ('bare',winner)}
        gates[stage]=passed(data[stage][winner],d['gate'])
        t.state['gates']=gates.copy()
        t.event(stage,'通过' if gates[stage] else '未过稳定性门槛')
        if stage=='validation':write_json(run/'validation.json',dict(at=now(),passed=gates[stage]))
    from .evolution_report import finalize
    finalize(t)

def evolve(t,mode,generations=2):
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:
        prior=accelerator(SOURCE/'bundle')
        if 'train' not in t.state['design']:
            d=plan(generations)
            write_json(t.run/'plan.json',d)
            t.state['design']=d
        else:d=read_json(t.run/'plan.json')
        previous=None
        for name in d.get('generations',['seed','mutant']):
            if name not in t.state['rounds']:
                # No test inputs or labels are passed back to Claude Code.
                generate(t,name,t.state['signals'][previous],t.state['rounds'][previous])
            if name not in t.state.get('signals',{}):screen(t,name,prior,d)
            previous=name
        finish(t,d,prior)
    finally:lock.unlink(missing_ok=True)
