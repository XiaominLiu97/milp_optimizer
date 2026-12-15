"""Baseline-only pilot. Never evaluates operators or feeds test labels to agents."""
from .operator_study import ROOT,instance,read_json,accelerator,digest,write_json,choose_profile,scenario_features
from .full_pipeline import acquire_lock
import json,random,sys
from pathlib import Path

BASE=ROOT/'runs/evolution/20261214-111524-43ad8e/bundle'

def profiles():
    rng=random.Random(95271)
    templates=[('Mesh',2,5,12,.74,250),('Mesh',2,6,14,.96,270),('Mesh',2,4,14,.54,50),
      ('Mesh',2,5,14,.52,98),('Mesh',2,7,14,.89,40),('Mesh',2,8,14,1.03,240),
      ('Mesh',3,2,11,.88,109),('Mesh',3,3,13,.88,53),('Mesh',3,2,13,1.04,41),
      ('DGX1',1,2,10,.64,253),('DGX1',1,3,11,1.06,90),('NDv2',1,2,10,.94,276),
      ('NDv2',2,1,9,1.33,314),('Mesh',3,3,12,1.39,250),('DGX1',1,2,11,1.14,495),
      ('Mesh',2,6,13,1.48,1050),('Mesh',2,4,13,.70,1125),('Mesh',2,5,14,.63,1150)]
    for rep in range(5):
        for idx,(top,n,c,h,bw,lat) in enumerate(templates):
            m=instance(f'{top}-{idx:02}-{rep}',top,size=n,chunks=c,epochs=h+(rep%2),bandwidth=round(bw*rng.uniform(.96,1.04),5),latency=round(lat*rng.uniform(.98,1.04)))
            t=m['params']['TopologyParams']
            t['chunk_size']=round(rng.uniform(.0609,.0642),6)
            if rep and top=='Mesh':
                links=[(i,j) for i in range(n*n) for j in range(n*n) if abs(i//n-j//n)+abs(i%n-j%n)==1]
                t['link_overrides']=[dict(src=i,dst=j,bandwidth_GBps=rng.choice([38,55,75,142,163]),latency_us=rng.choice([32,193,1144])) for i,j in rng.sample(links,rep+1)]
            yield m

def control(engine,p):
    return choose_profile(engine.policy['selector'],scenario_features(engine.module.describe(p),p))['settings']

def extra_profiles(engine):
    rng=random.Random(7337)
    for rep in range(5):
        for idx,(top,n,c,h,bw) in enumerate([('DGX1',1,2,10,.64),('NDv2',2,1,9,1.33),('NDv2',1,2,10,.92)],18):
            item=instance(f'{top}-{idx}-{rep}',top,size=n,chunks=c,epochs=h,bandwidth=bw,latency=271)
            t=item['params']['TopologyParams']
            t['chunk_size']=round(rng.uniform(.0609,.0642),6)
            meta=engine.module.describe(item['params'])
            links=[(i,j) for i,row in enumerate(meta['capacity']) for j,x in enumerate(row) if x>0]
            t['link_overrides']=[dict(src=i,dst=j,bandwidth_GBps=rng.choice([37,83,155]),latency_us=rng.choice([42,1144])) for i,j in rng.sample(links,4)]
            yield item

def pilot(folder,deep=False,extra=False):
    folder.mkdir(parents=True,exist_ok=True)
    if digest(BASE/'manifest.json')!=read_json(BASE.parent/'audit.json')['manifest']:raise ValueError('Baseline changed')
    engine=accelerator(BASE)
    f=folder/('extra.jsonl' if extra else 'deep.jsonl' if deep else 'pilot.jsonl')
    picks={r['id'] for r in map(json.loads,(folder/'pilot.jsonl').read_text().splitlines()) if r['status']=='timelimit' and r['nodes']==1 and r['id'][-1] in '024'} if deep else None
    done={json.loads(line)['id'] for line in f.read_text().splitlines()} if f.exists() else set()
    for item in (extra_profiles(engine) if extra else profiles()):
        if item['id'] in done or deep and item['id'] not in picks:continue
        p=item['params']
        act=dict(profile='fixed',formulation='inventory',operators=[],settings=control(engine,p))
        r,_=engine.solve(p,6 if deep else 1.15,997,warm_start='off',experiment=act)
        if r['verification_errors']:raise ValueError('Original feasibility')
        result={k:r[k] for k in ('status','solve_seconds','nodes','lp_iterations','gap','objective','primal_bound','dual_bound','effective_topology_sha256','n_vars','n_cons','settings')}
        with f.open('a',encoding='utf8') as out:print(json.dumps(dict(**item,**result)),file=out)
        print(item['id'],r['status'],round(r['solve_seconds'],2),r['nodes'],r['lp_iterations'],flush=True)
if __name__=='__main__':
    acquire_lock(ROOT/'runs/joint.lock')
    try:pilot(Path(sys.argv[1]),'--deep' in sys.argv,'--extra' in sys.argv)
    finally:(ROOT/'runs/joint.lock').unlink(missing_ok=True)
