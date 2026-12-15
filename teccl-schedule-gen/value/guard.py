"""Supplementary paired benchmark after observing large-graph regression."""
import json
import torch
from scale.suite import write
from .critic import OUT, load_value
from .benchmark import test_case,instances
from .search import guarded
from .report import compare
from v3.infer import WEIGHTS,load,run


def main():
    torch.set_num_threads(1)
    actor,value=load(WEIGHTS),load_value()
    methods={'v3':lambda s:(run(actor,s),{}),'guard':lambda s:guarded(actor,value,s)}
    methods['guard'](next(instances(False))[2])
    rows=[]
    for split,key,spec,opt in list(instances(False))+[r for r in instances(True) if r[1]=='16-ring-c2']:
        results=test_case(spec,opt,methods,3,False,False)
        assert results['guard']['slots']<=results['v3']['slots']
        rows.append(dict(key=key,spec=spec,results=results,opt=opt))
    stats=compare(rows[:-1],'v3','guard')
    stats.update(comparisons=sum(r['results']['guard']['meta']['compared_v3'] for r in rows[:-1]),
                 optimal=sum(r['results']['guard']['slots']==r['opt'] for r in rows[:-1]))
    print(stats)
    print({k:(v['slots'],v['ms']) for k,v in rows[-1]['results'].items()})
    write(OUT/'guard.json',dict(stats=stats,rows=rows))


if __name__=='__main__':
    main()
