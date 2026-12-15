"""Paired CPU benchmark for the full-size discrete FMIP and frozen Gen."""
import time, hashlib, json, logging
import numpy as np
import torch
from scale.suite import check,write
from simulator import Network,replay
from verify import verify
from value.benchmark import instances
from value.search import solve as gen
from value.critic import load_value
from v2.data import read
from v3.infer import WEIGHTS,load as load_actor
from fmip_teccl.bench import scip_solve, ms
from .model import Graph, Batch, OUT,load
from .sample import sample

def solve(spec,m,temp):
    """PS run plus raw diagnostic, sharing predictions on common horizons."""
    start=time.perf_counter()
    net=Network(spec)
    use_flow=m is not None
    if use_flow:
        torch.manual_seed(42)
    attempts=[]
    raw=[]
    plan=None
    raw_plan=None
    primary_elapsed=None
    raw_elapsed=ms(start)
    for h in range(net.lower,net.lower+3):
        tick=time.perf_counter()
        g=Graph(net,h)
        row=dict(h=h,variables=len(g.moves),build_ms=ms(tick))
        p=None
        if use_flow:
            t=time.perf_counter()
            p=sample(m,Batch([g]),temp)
            y=(p>.5).astype(int)
            ok=bool(g.feasible(y))
            if ok:
                raw_plan=g.decode(y)
            row.update(raw_ok=ok,network_ms=ms(t))
            raw_elapsed+=ms(tick)
            raw.append(dict(row,status='raw' if ok else 'invalid'))
            if ok:
                if primary_elapsed is None:
                    plan=raw_plan
                    attempts.append(dict(row,status='raw'))
                    primary_elapsed=ms(start)
                break
        if primary_elapsed is None:
            t=time.perf_counter()
            plan,status=scip_solve(g,p)
            attempts.append(dict(row,status=status,scip_ms=ms(t)))
            if plan or status=='timelimit' or h==net.lower+2:
                primary_elapsed=ms(start)
                if not use_flow:
                    break
    out={'fmip_ps' if use_flow else 'compact':(plan,attempts,primary_elapsed)}
    if use_flow:
        out['raw']=(raw_plan,raw,raw_elapsed)
    return out

def validate(spec,result,opt):
    for name,r in result.items():
        for plan in r['plans']:
            if plan:
                check(spec,plan)
                replay(Network(spec),plan)
                verify(Network(spec),plan)
                assert len(plan)>=opt
        # Median elapsed run is selected independently of quality or optimal length.
        mid=int(np.argsort(r['times'],kind='stable')[len(r['times'])//2])
        r['schedule']=r['plans'][mid]
        r['meta']=r['records'][mid]
        r['ms']=r['times'][mid]
        r['slots']=len(r['schedule']) if r['schedule'] else None
        r['all_slots']=[len(p) if p else None for p in r['plans']]
        if all(p==r['schedule'] for p in r['plans']):
            del r['plans']

def main():
    torch.set_num_threads(1)
    logging.getLogger().setLevel(logging.ERROR)
    tr=json.loads((OUT/'training.json').read_text())
    selection=json.loads((OUT/'selection.json').read_text())
    assert tr['history'][-1]['epoch']==300 and len(selection['validation'])==60
    model=load(OUT/'selected.pt')
    actor=load_actor(WEIGHTS)
    critic=load_value()
    temp=selection['temperature']
    def run(spec,method):
        if method=='gen':
            tick=time.perf_counter()
            plan,detail=gen(actor,critic,spec,seed=42,steps=1,width=2)
            return dict(gen=(plan,detail,ms(tick)))
        return solve(spec,model if method=='fmip_ps' else None,temp)
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    cfg=dict(fmip=sha(OUT/'selected.pt'),gen=sha(WEIGHTS),
             critic=sha(OUT.parents[1]/'value/outputs/critic.pt'),epoch=selection['best']['epoch'],
             steps=12,samples=10,temperature=temp,k0=.30,k1=.03,delta=.10,
             seed=42,repeats=3,threads=1,scip_seconds=3,limit_horizons=3)
    assert cfg['fmip']==selection['sha256']
    methods=['gen','fmip_ps','compact']
    warm=read('data','val')[0]['spec']
    for method in methods:
        run(warm,method)
    for i,(split,key,spec,opt) in enumerate(instances(False),1):
        out=OUT/'verified'/(key+'.json')
        if out.exists():
            old=json.loads(out.read_text())
            assert old['config']==cfg and old['spec']==spec
            continue
        result={}
        for rep in range(cfg['repeats']):
            shift=(i+rep)%len(methods)
            for method in methods[shift:]+methods[:shift]:
                for name,(plan,details,elapsed) in run(spec,method).items():
                    r=result.setdefault(name,dict(plans=[],records=[],times=[]))
                    r['plans'].append(plan)
                    r['records'].append(details)
                    r['times'].append(elapsed)
        validate(spec,result,opt)
        original=json.loads((OUT.parents[1]/'value/outputs/main'/(key+'.json')).read_text())
        assert spec==original['spec'] and original['results']['fast']['schedule']==result['gen']['schedule']
        write(out,dict(split=split,key=key,spec=spec,opt=opt,config=cfg,results=result))
        print(i,key,{k:(v['slots'],round(v['ms'],2)) for k,v in result.items()})
if __name__=='__main__':
    main()
