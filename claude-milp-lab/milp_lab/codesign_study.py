"""Offline V7 factorial study. The split, release gates and arm definitions precede training."""
from pathlib import Path
import json,random,shutil
from statistics import geometric_mean
from .hard_study import (BASE,ROOT,records,control,discrete,read_json,write_json,digest,
    proven,same_quality,metrics,cost,accelerator,seal_bundle,acquire_lock,now)
from .adaptive_study import plan,stats,pair_details,instrument
from .codesign_team import generate
FILES=['codesign_callbacks.py','adaptive_callbacks.py','joint_inventory.py','evolution_kernel.py']
OPS=['presol','heur','prop','sepa','branch']
ARMS={'fixed':[],'milp':[],'scip':OPS,'joint':OPS}
def hashes():
    return {name:digest(Path(__file__).with_name(name)) for name in FILES}

def source():
    marker='        if compact:\n'
    src=instrument()
    if src.count(marker)!=1:raise ValueError('Runtime changed')
    return src.replace(marker,"""        model_stats={}
        if compact and decision.get('codesign'):
            model,lift,removed,model_stats=load_module(self.root/'joint_inventory.py').build(meta,params,self.policy['generations'][decision['generation']])
        elif compact:
""").replace("'operator_stats':op_stats,","'operator_stats':op_stats,'model_stats':model_stats,").replace('evolution_callbacks.py','codesign_callbacks.py')

def prepare(t):
    dst=t.run/'engine'
    d=t.state['design']
    if hashes()!=d['adapter']:raise ValueError('Adapter drift')
    if (t.run/'freeze.json').exists():
        if digest(dst/'manifest.json')!=read_json(t.run/'freeze.json')['manifest']:raise ValueError('Frozen solver drift')
        return accelerator(dst)
    if not dst.exists():shutil.copytree(BASE,dst,ignore=shutil.ignore_patterns('__pycache__'))
    for name in FILES:shutil.copyfile(Path(__file__).with_name(name),dst/name)
    (dst/'solve.py').write_text(source(),encoding='utf8')
    policy=read_json(BASE/'policy.json')
    pool=policy['generations']={}
    for name,r in t.state['rounds'].items():
        pool[name]=r['programs']
    policy['evolution']=dict(formulation='inventory',profile='fixed',operators=[])
    write_json(dst/'policy.json',policy)
    seal_bundle(dst)
    return accelerator(dst)

def variants(gen):
    return {name:[gen,name] for name in ARMS}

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
                decision=dict(profile=name,formulation='inventory',generation=gen,operators=ARMS[arm],settings=cfg,codesign=arm in ('milp','joint'))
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

def feedback(rows):
    results=stats(rows)
    report={}
    for k,m in results.items():
        group=[x for x in rows if x['profile']==k]
        report[k]=dict(reward=round(m['reward'],4),proofs=m['proofs'],lost=m['lost'],nodes=m['nodes'],lp=m['lp'],
            variables=sum(x['n_vars'] for x in group),constraints=sum(x['n_cons'] for x in group),
            preparation=round(sum(x['preparation_seconds'] for x in group),3),
            changes={a:sum(x['model_stats'][a] for x in group) for a in group[0]['model_stats']},
            plugins={a:[x['calls'],x['actions'],x['skipped'],round(x['seconds'],4),x['errors']] for a,x in m['operators'].items()})
    return dict(scores=report,plugin_columns='calls,actions,skips,seconds,errors',
        backend_incremental=round(results['joint']['reward']/results['milp']['reward'],4),
        model_incremental=round(results['joint']['reward']/results['scip']['reward'],4),
        objective='Recover lost proofs and improve cold joint speed. Rewrite one MILP algorithm, one backend. Reduce unhelpful work, including choosing sparse or no additional rows if hurts. Pure GPU graph. No instance id.')
    
def experiment(t,pool):
    if digest(BASE/'manifest.json')!=read_json(BASE.parent/'audit.json')['manifest']:raise ValueError('Changed baseline')
    path=t.run/'protocol.json'
    if not path.exists():
        shutil.copyfile(pool/'pilot.jsonl',t.run/'pilot.jsonl')
        spec=plan(t.run)
        spec.update(adapter=hashes(),arms=ARMS,seeds=dict(first=[997],second=[997],train=[997],validation=[997],test=[997,4621]),
                    criterion='V6 split. Two generations on training screen. Rank joint by proof retention then penalized cold cost; confirm on remaining train. Freeze before validation or test.',
                    release='Joint reward >1.03 on validation and test, both test seeds >1, lower test clustered 95% >1, no lost proofs, feasible losses or callback errors, active plugins.')
        write_json(path,spec)
    d=t.state['design']=read_json(path)
    splits=d['splits']
    t.cache={(r['stage'],r['instance_id'],r['seed'],r['profile']):r for r in records(t.run/'measurements.jsonl')}
    screen=[x for x in splits['train'] if x['id'] in d['screen']]
    def rank(scores):
        m=scores['joint']
        return (-m['errors'],-m['lost'],-m['lostFeasible'],m['reward'])
    for gen in ('first','second'):
        if gen=='second' and gen not in t.state['rounds']:
            signals=feedback([r for r in t.cache.values() if r['stage']=='first'])
            generate(t,gen,signals,t.state['rounds']['first'])
        engine=prepare(t)
        small=t.run/(gen+'-checks.json')
        if not small.exists():
            from .codesign_check import check
            mesh=next(x for x in reversed(splits['train']) if x['params']['TopologyParams']['name']=='Mesh')
            write_json(small,check(engine,gen,mesh['params']))
            t.event('原模型核验',gen+' · 3 组小规模实例，四组对照')
        measure(t,engine,gen,screen,variants(gen))
    g=max(('first','second'),key=lambda k:rank(t.state['results'][k]))
    arm='joint'
    res=measure(t,engine,'train',[x for x in splits['train'] if x not in screen],variants(g))
    fr=t.run/'freeze.json'
    if not fr.exists():
        write_json(fr,dict(generation=g,arm=arm,protocol=digest(path),time=now(),manifest=digest(t.run/'engine/manifest.json')))
    frozen=t.state['frozen']=read_json(fr)
    if (g,arm,digest(path),digest(t.run/'engine/manifest.json'))!=(frozen['generation'],frozen['arm'],frozen['protocol'],frozen['manifest']):
        raise ValueError('Freeze mismatch')
    if not any(x['stage']=='冻结候选' for x in t.state['events']):t.event('冻结候选',g+' / '+arm)
    for stage in ('validation','test'):measure(t,engine,stage,splits[stage],variants(g))
    from .codesign_report import finalize
    finalize(t)

def run(t,pool):
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:experiment(t,pool)
    finally:lock.unlink(missing_ok=True)
