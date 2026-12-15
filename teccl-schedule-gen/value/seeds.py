"""Five fixed seed sensitivity study. Use per-instance schedules, not best-of-N."""
import json
import torch
from scale.suite import check,write
from simulator import Network,replay
from .benchmark import instances
from .critic import OUT, load_value
from .search import solve
from v3.infer import WEIGHTS,load,run


def main():
    torch.set_num_threads(1)
    value,actor=load_value(),load(WEIGHTS)
    width=json.loads((OUT/'validation.json').read_text())['selected']
    results=[]
    for seed in range(42,47):
        counters={m:0 for m in ('v3','one','bound','fast','quality')}
        for split,key,spec,opt in instances(False):
            ref=json.loads((OUT/'main'/(key+'.json')).read_text())
            row=dict(key=key,seed=seed,opt=opt,epoch_ms=spec['epoch_seconds']*1000)
            for name in counters:
                if seed==42:
                    plan=ref['results'][name]['schedule']
                elif name in ('v3','one'):
                    plan=run(actor,spec,seed,steps=4 if name=='v3' else 1)
                else:
                    plan,_=solve(actor,None if name=='bound' else value,spec,seed=seed,
                                 steps=4 if name=='quality' else 1,width=width)
                check(spec,plan)
                replay(Network(spec),plan)
                row[name]=len(plan)
                assert len(plan)>=opt
                counters[name]+=int(len(plan)==opt)
            assert row['quality']<=row['v3'] and row['fast']<=row['one']
            results.append(row)
        print(seed,counters,flush=True)
    assert len(results)==480
    write(OUT/'seeds.json',results)


if __name__=='__main__':
    main()
