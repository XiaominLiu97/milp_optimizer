"""Blocked factorial experiment. The baseline is part of every randomized block."""
from itertools import combinations
from math import prod
from statistics import geometric_mean
import json,random,shutil,math,hashlib
from pathlib import Path
from .backend_team import generate,IDS
from .hard_pool import BASE,control
from .joint_pipeline import (accelerator,acquire_lock,ROOT,read_json,write_json,digest,
                             seal_bundle,proven,same_quality,now)

ARMS={'fixed':[]}
for size in range(1,4):
    ARMS.update({'+'.join(a):list(a) for a in combinations(IDS,size)})

def records(f):
    return list(map(json.loads,f.read_text(encoding='utf8').splitlines())) if f.exists() else []

def discrete(engine,p):
    meta=engine.module.describe(p)
    dt=meta['epoch_duration']
    ip=p['InstanceParams']
    links=[]
    for i,row in enumerate(meta['capacity']):
        for j,cap in enumerate(row):
            if cap<=0:continue
            a=meta['alpha'][i][j]/dt
            w=math.ceil(1/(cap*dt))
            links.append([i,j,math.ceil(a) if a>ip.get('alpha_threshold',.1) else 0,w,math.floor(w*cap*dt)])
    return hashlib.sha256(json.dumps([meta['switch_indices'],links,meta['num_epochs'],ip['num_chunks']]).encode()).hexdigest()

def plan(pool):
    engine=accelerator(BASE)
    pilot=records(pool/'pilot.jsonl')+records(pool/'extra.jsonl')
    deep=records(pool/'deep.jsonl')
    assert len({i['id'] for i in pilot})==105
    seen=set()
    duplicates=[]
    tree={i['id'] for i in deep if i['nodes']>1}
    splits=dict(train=[],validation=[],test=[])
    for x in sorted(pilot,key=lambda x:x['id'] not in tree):
        if x['lp_iterations']<300 and x['id'] not in tree:continue
        i=x['id']
        key=discrete(engine,x['params'])
        if key in seen:
            duplicates.append(i)
            continue
        seen.add(key)
        split='test' if i[-1] in '34' else 'validation' if i[-1]=='1' and i.split('-')[1] in ['00','01','02','06','09','15'] else 'train'
        limit=6 if i in tree else (2.8 if x['status']=='timelimit' else 1.65)
        splits[split].append(dict(id=i,params=x['params'],limit=limit,tree=i in tree,discrete=key,
                        fingerprint=x['effective_topology_sha256'],pilot_lp=x['lp_iterations']))
    hashes=[x['fingerprint'] for s in splits.values() for x in s]
    assert len(set(hashes))==len(hashes)
    return dict(pool=str(pool),pilot=len(pilot),deep=len(deep),splits=splits,duplicates=duplicates,
        criterion='pilot LP >= 300 or baseline nodes > 1 in deep pilot',screen=['Mesh-04-0','Mesh-00-0','DGX1-09-0'],
        baseline=digest(BASE/'manifest.json'),model=digest(BASE/'compact_inventory.py'),
        adapter=digest(Path(__file__).with_name('hard_callbacks.py')),arms=ARMS,
        protocol='Screen each generation on identical 3 training cases. Train two nominees on remaining training cases. Freeze winner. Validate and test against fixed. Test full factorial plus second paired seed. Require both validation and test >1.05, no proof losses, active and error-free.',
        seeds=dict(screen=[1901],train=[2029],validation=[2111,2213],test=[2341],repeat=[2503]))

def engine_for(t):
    dst=t.run/'engine'
    if (t.run/'freeze.json').exists():
        if digest(dst/'manifest.json')!=read_json(t.run/'freeze.json')['manifest']:raise ValueError('Frozen bundle mismatch')
        return accelerator(dst)
    if not dst.exists():shutil.copytree(BASE,dst,ignore=shutil.ignore_patterns('__pycache__'))
    src=Path(__file__).with_name('hard_callbacks.py')
    if digest(src)!=t.state['design']['adapter']:raise ValueError('Adapter changed')
    shutil.copyfile(src,dst/'evolution_callbacks.py')
    policy=read_json(BASE/'policy.json')
    policy['generations']={k:v['programs'] for k,v in t.state['rounds'].items()}
    policy['evolution']=dict(profile='fixed',formulation='inventory',operators=[])
    write_json(dst/'policy.json',policy)
    seal_bundle(dst)
    return accelerator(dst)

def cost(x):
    return x['pipeline_seconds'] if proven(x) else 2*x['time_limit']+x['preparation_seconds']

def metrics(rows):
    by={(x['instance_id'],x['seed'],x['profile']):x for x in rows}
    out={}
    for name in dict.fromkeys(x['profile'] for x in rows):
        pairs=[(by[i,s,'fixed'],r) for (i,s,k),r in by.items() if k==name]
        ok=[(a,b) for a,b in pairs if proven(a) and proven(b)]
        ops={}
        for _,r in pairs:
            for k,counts in r['operator_stats'].items():
                d=ops.setdefault(k,{})
                for f in ('calls','actions','events','inferences','errors','rejected','seconds'):
                    d[f]=d.get(f,0)+counts[f]
        out[name]=dict(n=len(pairs),reward=geometric_mean(cost(a)/cost(b) for a,b in pairs),
            solved=len(ok),speed=geometric_mean(cost(a)/cost(b) for a,b in ok) if ok else None,
            wins=sum(cost(a)>cost(b) for a,b in ok),
            proofs=sum(proven(b) for a,b in pairs),
            lost=sum(proven(a) and not proven(b) for a,b in pairs),
            rescued=sum(proven(b) and not proven(a) for a,b in pairs),
            nodes=sum(b['nodes'] for _,b in pairs),lp=sum(b['lp_iterations'] for _,b in pairs),
            trees=sum(b['nodes']>1 for _,b in pairs),operators=ops,
            active=sum(any(s['actions'] for s in b['operator_stats'].values()) for _,b in pairs),
            errors=sum(d['errors'] for d in ops.values()))
    for name,m in out.items():
        parts=ARMS.get(name,[])
        if len(parts)>1 and all(p in out for p in parts):
            m['vs_single']=m['reward']/max(out[p]['reward'] for p in parts)
            m['interaction']=m['reward']/prod(out[p]['reward'] for p in parts)
            m['marginals']={p:m['reward']/out['+'.join(q for q in parts if q!=p)]['reward'] for p in parts}
    return out

def measure(t,engine,stage,items,seeds,variants):
    rows=[]
    total=len(items)*len(seeds)*len(variants)
    t.state['status']='running'
    t.event(stage,f'{total} 次配对求解')
    for item in items:
        p=item['params']
        settings=control(engine,p)
        for seed in seeds:
            order=list(variants)
            random.Random(f"{item['id']}.{seed}").shuffle(order)
            block=[]
            for name in order:
                g,arm=variants[name]
                key=(stage,item['id'],seed,name)
                r=t.cache.get(key)
                if r is None:
                    decision=dict(profile=name,generation=g,formulation='inventory',operators=ARMS[arm],settings=settings)
                    r,_=engine.solve(p,item['limit'],seed,warm_start='off',experiment=decision)
                    for field in ('schedule','effective_topology','features'):r.pop(field,None)
                    r.update(stage=stage,instance_id=item['id'],profile=name,time_limit=item['limit'])
                    if r['verification_errors'] or (r['objective'] is not None and not r['feasible']) or r['status']=='optimal' and not proven(r):
                        raise ValueError('Verification failed '+str(key))
                    with (t.run/'measurements.jsonl').open('a',encoding='utf8') as f:print(json.dumps(r,allow_nan=False),file=f)
                    t.cache[key]=r
                if (r['formulation']!='inventory' or r['settings']!=settings or r['effective_topology_sha256']!=item['fingerprint']
                    or r['selection']['operators']!=ARMS[arm] or r['selection']['generation']!=g):raise ValueError('Invalid pair '+str(key))
                if proven(r) and any(proven(a) and not same_quality(r,a) for a in block):raise ValueError('Proof mismatch '+str(key))
                block.append(r)
                rows.append(r)
                t.state['progress']=dict(stage=stage,done=len(rows),total=total,item=item['id'],profile=name,seed=seed)
                if len(rows)%4==0:t.save()
            t.state['results'][stage]=metrics(rows)
            t.save()
    t.event(stage,'完成')
    return t.state['results'][stage]

def nominate(m):
    eligible=[k for k,s in m.items() if k!='fixed' and not s['errors']]
    if not eligible:raise ValueError('No valid challenger')
    return max(eligible,key=lambda k:(bool(m[k]['active']),-m[k]['lost'],m[k]['reward']))

def run(t,pool):
    if digest(BASE/'manifest.json')!=read_json(BASE.parent/'audit.json')['manifest']:raise ValueError('Baseline changed')
    accelerator(BASE)
    path=t.run/'protocol.json'
    if not path.exists():write_json(path,plan(pool))
    d=t.state['design']=read_json(path)
    split=d['splits']
    seeds=d['seeds']
    t.cache={(r['stage'],r['instance_id'],r['seed'],r['profile']):r for r in records(t.run/'measurements.jsonl')}
    screen=[x for x in split['train'] if x['id'] in d['screen']]
    if len(screen)!=3:raise ValueError('Missing training screening examples')
    nominees={'fixed':('first','fixed')}
    for gen in ('first','second'):
        if gen=='second' and gen not in t.state['rounds']:
            scores=t.state['results']['first']
            evidence=dict(aggregate={k:{'reward':round(s['reward'],4),'proof_losses':s['lost'],'rescues':s['rescued'],
                'actions':{op:v['actions'] for op,v in s['operators'].items()},'LP':s['lp'],'nodes':s['nodes']} for k,s in scores.items()},
                singles={op:scores[op]['operators'][op] for op in IDS},
                cases=[dict(case=r['instance_id'],arm=r['profile'],proof=proven(r),nodes=r['nodes'],lp=r['lp_iterations'],
                    cost=round(cost(r),4),actions={k:v['actions'] for k,v in r['operator_stats'].items()})
                    for r in t.cache.values() if r['stage']=='first' and r['profile'] in ('fixed',*IDS)])
            generate(t,gen,evidence,t.state['rounds']['first'])
        e=engine_for(t)
        scores=measure(t,e,gen,screen,seeds['screen'],{k:(gen,k) for k in ARMS})
        nominees[gen]=(gen,nominate(scores))
    t.state['nominees']=nominees
    train=measure(t,e,'train',[x for x in split['train'] if x not in screen],seeds['train'],nominees)
    winner=nominate(train)
    g,arm=nominees[winner]
    frozen=t.run/'freeze.json'
    if not frozen.exists():
        write_json(frozen,dict(generation=g,arm=arm,nominees=nominees,time=now(),manifest=digest(t.run/'engine/manifest.json'),protocol=digest(path)))
    fr=t.state['frozen']=read_json(frozen)
    if (g,arm,digest(t.run/'engine/manifest.json'),digest(path))!=(fr['generation'],fr['arm'],fr['manifest'],fr['protocol']):
        raise ValueError('Freeze mismatch')
    if not any(x['stage']=='冻结候选' for x in t.state['events']):t.event('冻结候选',g+' / '+arm)
    pair={k:(g,k) for k in ['fixed',arm]}
    measure(t,e,'validation',split['validation'],seeds['validation'],pair)
    measure(t,e,'test',split['test'],seeds['test'],{k:(g,k) for k in ARMS})
    measure(t,e,'repeat',split['test'],seeds['repeat'],pair)
    from .hard_report import finalize
    finalize(t)

def evolve(t,pool):
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:run(t,pool)
    finally:lock.unlink(missing_ok=True)
