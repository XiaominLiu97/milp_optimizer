"""Independently verify exported schedules and the compact MILP representation."""
import json
import numpy as np
import torch
from collections import Counter
from scale.suite import check,write
from verify import verify
from v2.data import read
from value.benchmark import instances
from .core import Graph, Network, OUT, load
from .bench import predict

def diagnose(m,net,r):
    # Replay the timed random stream. Use opt only to select a diagnostic row.
    torch.manual_seed(42)
    for h in range(net.lower,r['opt']+1):
        g=Graph(net,h)
        y=(predict(m,g)>.5).astype(int)
    slack=g.a@y-g.b
    forwarded=g.r[:,3].astype(bool)
    received=slack[:g.nd]
    stats=dict(missing=int((received<0).sum()),duplicate=int((received>0).sum()),
               capacity=int(((slack>0)&~forwarded&(g.r[:,0]==0)).sum()),
               causality=int((slack[forwarded]>0).sum()))
    raw=r['results']['raw']
    # A larger candidate horizon can still finish early. Compare this attempt only.
    trial=next(x for x in raw['meta'] if x['h']==r['opt'])
    assert (sum(stats.values())==0)==trial['raw_ok'], (r['key'],stats,trial)
    if g.feasible(y):
        assert g.decode(y)==raw['schedule']
    return stats

def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    counts=Counter()
    torch.set_num_threads(1)
    m=load()
    violations={}
    for folder,split in [('data','train'),('v2/extra','train'),('data','val')]:
        for row in read(folder,split):
            g=Graph(Network(row['spec']),len(row['schedule']))
            y=g.labels(row['schedule'])
            assert [sorted(a) for a in g.decode(y)]==[sorted(a) for a in row['schedule']]
            assert not g.feasible(np.zeros_like(y))
            counts[split+'_roundtrips']+=1
    proofs={r['key']:r for r in json.loads((OUT.parents[1]/'value/outputs/audit.json').read_text())['cases']}
    for split,key,spec,opt in instances(False):
        r=json.loads((OUT/'verified'/(key+'.json')).read_text())
        net=Network(spec)
        assert r['spec']==spec and r['opt']==opt==proofs[key]['slots']
        assert proofs[key]['infeasible_horizons']==list(range(net.lower,opt))
        violations[key]=diagnose(m,net,r)
        for name,result in r['results'].items():
            assert len(result['times'])==3
            if not result['schedule']:
                assert result['slots'] is None
                continue
            plan=result['schedule']
            check(spec,plan)
            verify(net,plan)
            g=Graph(net,len(plan))
            y=g.labels(plan)
            assert len(plan)==result['slots']>=opt
            assert [sorted(a) for a in g.decode(y)]==[sorted(a) for a in plan]
            if not plan[-1]:
                counts['ends_with_wait']+=1
            counts[name]+=1
    write(OUT/'audit.json',dict(counts))
    write(OUT/'diagnosis.json',dict(violations=violations,instances_with_violation={
        k:sum(d[k]>0 for d in violations.values()) for k in next(iter(violations.values()))}))
    print(dict(counts))
if __name__=='__main__':
    main()
