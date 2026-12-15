"""Recheck every schedule under TE-CCL's original formulation and the archived certificates."""
from collections import Counter
import hashlib,json
from scale.suite import check,write
from simulator import Network
from verify import verify
from value.benchmark import instances
from .model import OUT,Graph

def main():
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    previous=json.loads((OUT.parents[1]/'value/outputs/audit.json').read_text())
    proofs={x['key']:x for x in previous['cases']}
    ck=hashlib.sha256((OUT/'selected.pt').read_bytes()).hexdigest()
    counts=Counter()
    allchecks=[]
    for split,key,spec,opt in instances(False):
        item=json.loads((OUT/'verified'/(key+'.json')).read_text())
        net=Network(spec)
        assert item['spec']==spec and item['config']['fmip']==ck
        assert item['opt']==opt==proofs[key]['slots']
        assert proofs[key]['infeasible_horizons']==list(range(net.lower,opt))
        for name,r in item['results'].items():
            assert len(r['times'])==3
            for plan in r.get('plans',[r['schedule']]):
                if not plan:
                    continue
                assert len(plan)>=opt
                check(spec,plan)
                verify(net,plan)
                g=Graph(net,len(plan))
                assert list(map(sorted,g.decode(g.labels(plan))))==list(map(sorted,plan))
            counts[name]+=int(bool(r['schedule']))
            allchecks.append(dict(key=key,method=name,slots=r['slots'],reference=opt,
                                  verified=bool(r['schedule']),optimal=r['slots']==opt))
    assert len(allchecks)==384
    write(OUT/'audit.json',dict(checked=counts,records=allchecks))
    print(dict(counts))
if __name__=='__main__':
    main()
