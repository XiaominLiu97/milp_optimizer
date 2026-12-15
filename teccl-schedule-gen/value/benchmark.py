"""Paired CPU benchmark of frozen baselines, lower-bound beam and learned value search."""
import argparse
import gc
import hashlib
import json
import logging
import time
from statistics import median

import torch

from simulator import Network, replay
from compare_direct import direct
from verify import verify
from v2.data import read
from v3.infer import load, WEIGHTS, run
from scale.suite import suite, check, write, OUT as SCALE
from .critic import OUT, load_value
from .search import solve


def instances(scale):
    if scale:
        for chunks in (1,2):
            for key,spec in suite():
                if chunks==2 and spec['nodes']>16 and spec['name']!='ring':
                    continue
                spec=spec | {'chunks':chunks}
                path=SCALE/'proof'/(key+'.json') if chunks==1 else SCALE/'multi'/'proof'/(key+'-c2.json')
                proof=json.loads(path.read_text())
                assert proof['spec']==spec
                check(spec,proof['schedule'])
                assert len(proof['schedule'])==Network(spec).lower
                yield 'scale',key+f'-c{chunks}',spec,len(proof['schedule'])
    else:
        seen={r['graph'] for folder in ('data','v2/extra') for r in read(folder,'train')}
        seen.update(r['graph'] for r in read('data','val'))
        for split in ('test','benchmark','stress'):
            rows=read('stress32' if split=='stress' else 'data',split)
            # Native benchmarks deliberately pair two chunk counts per graph.
            fingerprints={row['graph'] for row in rows}
            assert seen.isdisjoint(fingerprints)
            seen.update(fingerprints)
            for idx,row in enumerate(rows,1):
                yield split,f'{split}-{idx}',row['spec'],len(row['schedule'])


def test_case(spec,opt,methods,repeats,scip,inspect):
    # Rotate measurement order without changing actor noise.
    results={}
    names=list(methods)
    for iteration in range(repeats):
        for name in names:
            start=time.perf_counter()
            plan,meta=methods[name](spec)
            ms=(time.perf_counter()-start)*1000
            if name not in results:
                results[name]=dict(schedule=plan,times=[],meta=meta)
            assert results[name]['schedule']==plan
            results[name]['times'].append(ms)
        names=names[1:]+names[:1]
    if scip:
        start=time.perf_counter()
        plan,status=direct(spec,3.)
        ms=(time.perf_counter()-start)*1000
        if not plan and status!='timelimit':
            raise RuntimeError(status)
        results['milp']=dict(schedule=plan,times=[ms],meta=dict(status=status))
    for name,row in results.items():
        plan=row['schedule']
        row.update(ms=median(row['times']),slots=len(plan) if plan else None)
        if not plan:
            assert name=='milp'
            continue
        assert len(plan)>=opt
        if name=='milp':
            assert len(plan)==opt
        check(spec,plan)
        replay(Network(spec),plan)
        if inspect and name!='milp':
            verify(Network(spec),plan)
    if 'quality' in results:
        assert results['quality']['slots']<=results['v3']['slots']
        assert results['quality']['meta']['initial_slots']==results['v3']['slots']
    if 'one' in results:
        assert results['fast']['slots']<=results['one']['slots']
        assert results['fast']['meta']['initial_slots']==results['one']['slots']
    return results


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--scale',action='store_true')
    p.add_argument('--only')
    p.add_argument('--repeats',type=int)
    p.add_argument('--folder')
    args=p.parse_args()
    torch.set_num_threads(1)
    logging.getLogger().setLevel(logging.ERROR)
    actor=load(WEIGHTS)
    critic=load_value()
    width=json.loads((OUT/'validation.json').read_text())['selected']
    def make_search(steps,learned):
        return lambda s:solve(actor,critic if learned else None,s,steps=steps,width=width)
    methods={'v3':lambda s:(run(actor,s,steps=4),{}),
             'one':lambda s:(run(actor,s,steps=1),{}),
             'bound':make_search(1,False),'fast':make_search(1,True),
             'quality':make_search(4,True)}
    if args.scale:
        methods={k:methods[k] for k in ('v3','fast')}
    repeats=args.repeats or (1 if args.scale else 3)
    warm=read('data','val')[0]['spec']
    for method in methods.values():
        method(warm)
    if not args.scale:
        direct(warm,3.)
    target=OUT/(args.folder or ('scale' if args.scale else 'main'))
    config=dict(width=width,branches=4,seed=42,methods=list(methods),repeats=repeats,
             actor=hashlib.sha256(WEIGHTS.read_bytes()).hexdigest(),
             critic=hashlib.sha256((OUT/'critic.pt').read_bytes()).hexdigest(),
             single_thread=True,scip_seconds=None if args.scale else 3.)
    for idx,(split,key,spec,opt) in enumerate(instances(args.scale),1):
        if args.only and args.only not in key:
            continue
        out=target/(key+'.json')
        if out.exists():
            old=json.loads(out.read_text())
            if old['config']!=config or old['spec']!=spec:
                raise RuntimeError('Use another output folder for a new configuration')
            continue
        if args.scale:
            print('Starting',key,flush=True)
        results=test_case(spec,opt,methods,repeats,not args.scale,not args.scale)
        write(out,dict(key=key,split=split,spec=spec,opt=opt,config=config,results=results))
        if idx%10==0 or args.scale or idx==96:
            print(key,opt,{k:(r['slots'],round(r['ms'],2)) for k,r in results.items()},flush=True)
        gc.collect()


if __name__=='__main__':
    main()
