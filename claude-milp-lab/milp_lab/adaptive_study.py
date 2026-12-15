"""Pre-registered adaptive trigger trial with matched always-enabled controls."""
from pathlib import Path
import json,random,shutil
from collections import defaultdict
from statistics import geometric_mean
from .hard_study import (BASE,ROOT,records,control,discrete,read_json,write_json,digest,
    proven,same_quality,metrics,cost,accelerator,seal_bundle,acquire_lock,now)
from .adaptive_team import design

ADAPTER=Path(__file__).with_name('adaptive_callbacks.py')
ARMS={'fixed':[],'prop':['prop'],'sepa':['sepa'],'branch':['branch'],'joint':['prop','sepa','branch']}

def instrument():
    # Only log the deepest search node. Do not touch build, solve or verification.
    src=(BASE/'solve.py').read_text(encoding='utf8')
    token="'nodes':model.getNNodes(),"
    if src.count(token)!=1:raise ValueError('Unexpected baseline runtime')
    return src.replace(token,token+"'depth':model.getMaxDepth(),")

def prepare(t):
    dst=t.run/'engine'
    d=t.state['design']
    if digest(ADAPTER)!=d['adapter']:raise ValueError('Adapter drift')
    if (t.run/'freeze.json').exists():
        if digest(dst/'manifest.json')!=read_json(t.run/'freeze.json')['manifest']:raise ValueError('Frozen solver drift')
        return accelerator(dst)
    if not dst.exists():shutil.copytree(BASE,dst,ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile(ADAPTER,dst/'evolution_callbacks.py')
    (dst/'solve.py').write_text(instrument(),encoding='utf8')
    policy=read_json(BASE/'policy.json')
    pool=policy['generations']={}
    for name,r in t.state['rounds'].items():
        pool[name]=r['programs']
        pool[name+'_open']=dict(r['programs'],trigger=None)
    policy['evolution']=dict(formulation='inventory',profile='fixed',operators=[])
    write_json(dst/'policy.json',policy)
    seal_bundle(dst)
    return accelerator(dst)

def plan(pool):
    raw=records(pool/'pilot.jsonl')
    e=accelerator(BASE)
    seen=set()
    groups=defaultdict(list)
    for x in raw:
        if x['depth']<=0 or x['nodes']<2:continue
        i=x['id']
        p=x['params']
        if x['model']!=digest(BASE/'compact_inventory.py') or x['discrete']!=discrete(e,p) or x['settings']!=control(e,p):
            raise ValueError('Pilot provenance')
        if x['discrete'] in seen:continue
        seen.add(x['discrete'])
        groups[p['TopologyParams']['name']].append(dict(id=i,params=p,discrete=x['discrete'],depth=x['depth'],
            nodes=x['nodes'],lp=x['lp'],limit=round(max(4.5,min(8,1.4*x['seconds']+1)),1)))
    if len(seen)<14:raise ValueError('Expand natural branching sample before training')
    splits=dict(train=[],validation=[],test=[])
    for name,group in sorted(groups.items()):
        random.Random('v6.'+name).shuffle(group)
        for j,x in enumerate(group):
            # Within-topology stratification. No plugin measurements here.
            splits[('train','test','train','validation','test','train')[j%6]].append(x)
    train=splits['train']
    screen=[]
    for top in sorted(groups):
        eligible=[x for x in train if x['params']['TopologyParams']['name']==top]
        if eligible:screen.append(min(eligible,key=lambda x:(abs(x['depth']-5),x['id']))['id'])
    for x in sorted(train,key=lambda x:-x['depth']):
        if len(screen)>=3:break
        if x['id'] not in screen:screen.append(x['id'])
    return dict(pilot=len(raw),eligible=len(seen),splits=splits,screen=screen,arms=ARMS,
        model=digest(BASE/'compact_inventory.py'),baseline=digest(BASE/'manifest.json'),adapter=digest(ADAPTER),
        pilotFile=digest(pool/'pilot.jsonl'),seeds=dict(first=[997],second=[997],train=[997],validation=[997],test=[997,3527]),
        criterion='baseline maxDepth>0 and nodes>=2. Seed 997 is enriched. Seed 3527 is independent.',
        release='Require >1.03 on validation and combined test, >1 on both test seeds and lower clustered 95% bound >1. No lost proofs, failed callbacks or feasible losses, nonzero actions and skips. No test-time reselection.')

def stats(rows):
    out=metrics(rows)
    ref={(r['instance_id'],r['seed']):r for r in rows if r['profile']=='fixed'}
    for name,m in out.items():
        part=[r for r in rows if r['profile']==name]
        pairs=[(ref[r['instance_id'],r['seed']],r) for r in part]
        m.update(trees=sum(r['depth']>0 for r in part),depth=max(r['depth'] for r in part),
            gainedFeasible=sum(not a['feasible'] and b['feasible'] for a,b in pairs),
            lostFeasible=sum(a['feasible'] and not b['feasible'] for a,b in pairs),
            optimal=sum(x['status']=='optimal' for x in part))
        for op,values in m['operators'].items():
            for k in ('opportunities','enabled','skipped','tree_enabled','tree_skipped'):
                values[k]=sum(x['operator_stats'][op][k] for x in part)
    return out

def variants(gen,arm=None):
    if arm is None:
        return {**{k:[gen,k] for k in ARMS},'open':[gen+'_open','joint']}
    return dict(fixed=[gen,'fixed'],open=[gen+'_open',arm],adaptive=[gen,arm])

def pair_details(block):
    base=next(r for r in block if r['profile']=='fixed')
    return dict(id=base['instance_id'],seed=base['seed'],stage=base['stage'],entries={r['profile']:dict(
        reward=cost(base)/cost(r),seconds=r['pipeline_seconds'],status=r['status'],feasible=r['feasible'],
        depth=r['depth'],nodes=r['nodes'],lp=r['lp_iterations'],gap=r['gap'],objective=r['objective'],
        ops={k:{f:s[f] for f in ('actions','enabled','skipped','tree_enabled','tree_skipped','errors','trace')} for k,s in r['operator_stats'].items()}
    ) for r in block})

def measure(t,e,stage,items,arms):
    d=t.state['design']
    seeds=d['seeds'][stage]
    total=len(items)*len(arms)*len(seeds)
    t.event(stage,f'{total} 次串行求解')
    t.state.update(status='running')
    rows=[]
    history=t.state.setdefault('history',{})
    for x in items:
        p=x['params']
        cfg=control(e,p)
        for seed in seeds:
            block=[]
            order=list(arms)
            random.Random(x['id']+str(seed)).shuffle(order)
            for name in order:
                gen,arm=arms[name]
                key=(stage,x['id'],seed,name)
                decision=dict(profile=name,formulation='inventory',generation=gen,operators=ARMS[arm],settings=cfg)
                r=t.cache.get(key)
                if r is None:
                    r,_=e.solve(p,x['limit'],seed,warm_start='off',experiment=decision)
                    for field in ('schedule','effective_topology','features'):r.pop(field,None)
                    r.update(instance_id=x['id'],time_limit=x['limit'],profile=name,stage=stage)
                    if r['verification_errors'] or (r['objective'] is not None and not r['feasible']) or not (proven(r) or r['status']=='timelimit'):
                        raise ValueError('Unverified result '+str(key))
                    with (t.run/'measurements.jsonl').open('a',encoding='utf8') as f:print(json.dumps(r,allow_nan=False),file=f)
                    t.cache[key]=r
                if r['selection']!=decision or r['formulation']!='inventory' or r['settings']!=cfg:raise ValueError('Control mismatch')
                if proven(r) and any(proven(a) and not same_quality(a,r) for a in block):raise ValueError('Proof mismatch')
                rows.append(r)
                block.append(r)
                t.state['progress']=dict(stage=stage,done=len(rows),total=total,item=x['id'],profile=name,seed=seed)
                t.save()
            history['/'.join(map(str,(stage,x['id'],seed)))]=pair_details(block)
            t.state['results'][stage]=stats(rows)
            t.save()
    t.event(stage,'完成')
    return t.state['results'][stage]

def nominee(scores):
    choices=[k for k in scores if k not in ('fixed','open') and not scores[k]['errors']]
    if not choices:raise ValueError('No valid arm')
    return max(choices,key=lambda k:(scores[k]['active']>0,-scores[k]['lost'],scores[k]['reward']))

def feedback(rows):
    s=stats(rows)
    out={}
    for k,m in s.items():
        out[k]=dict(reward=round(m['reward'],5),proofs=m['proofs'],lost=m['lost'],rescued=m['rescued'],
             nodes=m['nodes'],lp=m['lp'],actions={op:[v['enabled'],v['skipped'],v['actions'],v['errors']] for op,v in m['operators'].items()})
    examples=[]
    for r in rows:
        if r['profile'] not in ('branch','prop','sepa'):continue
        op=r['operator_stats'][r['profile']]
        examples.append([r['profile'],r['depth'],r['lp_iterations'],r['status'],round(cost(r),4),op['actions'],op['trace'][-1:] or []])
    return dict(aggregate=out,counts='enabled, skipped, actions, errors. open=joint with all gates bypassed.',
        review='Check zero-based columns in separator. Always destructure for u,v,send,arrival,x,src,dest,D in rows. Return labels for outgoing senders. Repeated sends at 1 and 3 from any relabeled intermediate need its cutoff >=3. Branch actions equal prior enables on successful runs: use observed evidence and depth so the policy truly alternates skip/execute on depths 0..10 with zero stale. Revisit an unproductive family after LP progress.',
        examples=examples,schema='op, maxDepth, LP, status, cost, actions, sampled [depth,nodes,lp,available,inc,gap,actions,stale,effort]')

def experiment(t,pool):
    if digest(BASE/'manifest.json')!=read_json(BASE.parent/'audit.json')['manifest']:raise ValueError('Changed baseline')
    path=t.run/'protocol.json'
    if not path.exists():
        shutil.copyfile(pool/'pilot.jsonl',t.run/'pilot.jsonl')
        write_json(path,plan(t.run))
    d=t.state['design']=read_json(path)
    splits=d['splits']
    t.cache={(r['stage'],r['instance_id'],r['seed'],r['profile']):r for r in records(t.run/'measurements.jsonl')}
    screen=[x for x in splits['train'] if x['id'] in d['screen']]
    candidates={'fixed':['first','fixed']}
    for gen in ('first','second'):
        if gen=='second' and gen not in t.state['rounds']:
            signals=feedback([r for r in t.cache.values() if r['stage']=='first'])
            design(t,gen,signals,t.state['rounds']['first'])
        engine=prepare(t)
        res=measure(t,engine,gen,screen,variants(gen))
        candidates[gen]=[gen,nominee(res)]
    t.state['nominees']=candidates
    res=measure(t,engine,'train',[x for x in splits['train'] if x not in screen],candidates)
    g,arm=candidates[nominee(res)]
    fr=t.run/'freeze.json'
    if not fr.exists():
        write_json(fr,dict(generation=g,arm=arm,nominees=candidates,protocol=digest(path),time=now(),manifest=digest(t.run/'engine/manifest.json')))
    frozen=t.state['frozen']=read_json(fr)
    if (g,arm,digest(path),digest(t.run/'engine/manifest.json'))!=(frozen['generation'],frozen['arm'],frozen['protocol'],frozen['manifest']):
        raise ValueError('Freeze mismatch')
    if not any(x['stage']=='冻结候选' for x in t.state['events']):t.event('冻结候选',g+' / '+arm)
    for stage in ('validation','test'):measure(t,engine,stage,splits[stage],variants(g,arm))
    from .adaptive_report import finalize
    finalize(t)

def run(t,pool):
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:experiment(t,pool)
    finally:lock.unlink(missing_ok=True)
