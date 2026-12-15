"""Natural search screening. Preserve formulation, native presolve, heuristics and separation."""
from .hard_pool import BASE,instance,control
from .hard_study import ROOT,records,discrete,digest,accelerator,read_json,acquire_lock
from .worker import load_module
from pathlib import Path
import sys,random,json,time

def proposals(engine,series):
    rng=random.Random(7201+series)
    for i in range(180):
        if series==0:
            c,h,bw,alpha=[(5,10,.92,250),(6,11,1.,47),(4,10,.52,72),(6,12,1.1,222),
                          (5,11,.78,37),(4,9,.81,203),(7,12,1.,34),(5,10,.58,60)][i%8]
            top='Mesh' if i%10!=9 else 'DGX1'
            if top=='DGX1':c,h,bw,alpha=2,9,.71,273
        elif series==1:
            top='DGX1' if i%3==1 else 'Mesh'
            c,h,bw,alpha=(2,9,.68,269) if top=='DGX1' else [(6,12,1.07,244),(7,12,.98,36),(6,11,1.04,177),(5,10,.97,199)][(i//3+i)%4]
        else:
            top='DGX1' if i%4!=3 else 'Mesh'
            c,h,bw,alpha=(2,9 if i%4!=2 else 8,.68,198) if top=='DGX1' else ((7,12,.98,37) if i%8==3 else (6,12,1.12,238))
        item=instance(f'{top}-{series}-{i:03}',top,size=2 if top=='Mesh' else 1,chunks=c,epochs=h,
            bandwidth=round(bw*rng.uniform(.94,1.06),5),latency=round(alpha*rng.uniform(.9,1.1)))
        p=item['params']
        t=p['TopologyParams']
        t['chunk_size']=round(rng.uniform(.0609,.0642),6)
        meta=engine.module.describe(p)
        links=[(u,v) for u,row in enumerate(meta['capacity']) for v,x in enumerate(row) if x>0]
        n=rng.randrange(3,9) if series<2 else (3 if top=='DGX1' else rng.randrange(5,9))
        t['link_overrides']=[dict(src=u,dst=v,bandwidth_GBps=rng.choice([38,55,75,142,163]),latency_us=rng.choice([32,193,1144])) for u,v in rng.sample(links,n)]
        yield item

def sample(folder,series,count,limit):
    folder.mkdir(parents=True,exist_ok=True)
    if digest(BASE/'manifest.json')!=read_json(BASE.parent/'audit.json')['manifest']:raise ValueError('Baseline drift')
    e=accelerator(BASE)
    build=load_module(BASE/'compact_inventory.py').build
    setup=load_module(BASE/'runtime_worker.py').controlled_parameters
    f=folder/'pilot.jsonl'
    rows=records(f)
    known={r['discrete'] for r in rows}
    for i,item in enumerate(proposals(e,series)):
        if i>=count:break
        p=item['params']
        key=discrete(e,p)
        if key in known:continue
        known.add(key)
        m,_,_=build(e.module.describe(p),p)
        cfg=control(e,p)
        try:
            for k,v in cfg.items():m.setParam(k,v)
            setup(m,time_limit=limit,gap_limit=0,seed=997)
            # Only presence of depth-positive nodes is used. Do not measure speed here.
            m.setParam('limits/nodes',12)
            m.optimize()
            data=dict(**item,discrete=key,depth=m.getMaxDepth(),nodes=m.getNNodes(),lp=m.getNLPIterations(),
                status=str(m.getStatus()),seconds=m.getSolvingTime(),limit=limit,settings=cfg,seed=997,
                model=digest(BASE/'compact_inventory.py'))
        finally:m.freeProb()
        with f.open('a',encoding='utf8') as out:print(json.dumps(data,allow_nan=False),file=out)
        print(item['id'],data['status'],data['depth'],data['nodes'],round(data['seconds'],2),flush=True)
if __name__=='__main__':
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:sample(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]),float(sys.argv[4]))
    finally:lock.unlink(missing_ok=True)
