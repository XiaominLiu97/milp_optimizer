"""Select one beam width on validation only. Smallest total makespan; then lowest compute."""
import time
import numpy as np
import torch
from v2.data import read
from v3.infer import load, WEIGHTS, run
from scale.suite import check, write
from .search import solve
from .critic import load_value, OUT

if __name__=='__main__':
    torch.set_num_threads(1)
    actor,value=load(WEIGHTS),load_value()
    rows=read('data','val')
    summaries=[]
    for width in [0,1,2,3,5]:
        elapsed=[]
        lengths=[]
        for r in rows:
            t=time.perf_counter()
            plan,meta=solve(actor,value,r['spec'],width=width)
            elapsed.append(1000*(time.perf_counter()-t))
            check(r['spec'],plan)
            assert len(plan)>=len(r['schedule'])
            lengths.append(len(plan)-len(r['schedule']))
            if not width:
                assert plan==run(actor,r['spec'],steps=1)
                orig,stats=solve(actor,value,r['spec'],steps=4,width=0)
                assert orig==run(actor,r['spec'],steps=4)
        stats=dict(width=width,gap_slots=sum(lengths),optimal=lengths.count(0),
                   mean_ms=float(np.mean(elapsed)),median_ms=float(np.median(elapsed)))
        print(stats)
        summaries.append(stats)
    winner=min(summaries[1:],key=lambda m:(m['gap_slots'],m['width']))
    write(OUT/'validation.json',dict(rows=summaries,selected=winner['width']))
