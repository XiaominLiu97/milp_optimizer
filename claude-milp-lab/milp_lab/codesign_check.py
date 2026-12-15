"""Direct comparison with original formulation, including deliberately infeasible horizon."""
import tempfile
from types import SimpleNamespace
from pathlib import Path
from .codesign_study import prepare,hashes,plan,ARMS,control,read_json,same_quality,proven,write_json
def check(e,gen,p):
    evidence=[]
    for chunks,h in ((1,3),(1,9),(2,10)):
        params={**p,'InstanceParams':dict(p['InstanceParams'],num_chunks=chunks,num_epochs=h)}
        ref,_=e.solve(params,10,997,mode='original',warm_start='off')
        if not proven(ref):raise ValueError('Original smoke test not proven')
        for name,ops in ARMS.items():
            decision=dict(profile=name,generation=gen,formulation='inventory',operators=ops,
                        settings=control(e,params),codesign=name in ('joint','milp'))
            r,_=e.solve(params,10,997,warm_start='off',experiment=decision)
            if not same_quality(r,ref) or any(m['errors'] for m in r['operator_stats'].values()):
                raise ValueError(str((name,r['status'],r['objective'],r['verification_errors'],r['operator_stats']))[:700])
            evidence.append(dict(name=name,chunks=chunks,h=h,status=r['status'],objective=r['objective'],
                          model=r['model_stats'],actions={k:v['actions'] for k,v in r['operator_stats'].items()}))
    return evidence

if __name__=='__main__':
    import sys
    with tempfile.TemporaryDirectory() as tmp:
        d=plan(Path('runs/tree-pools/v6'))
        d['adapter']=hashes()
        if len(sys.argv)>1:
            r=read_json(Path(sys.argv[1]))
        else:
            # Exercise every structural edit without waiting for an API.
            tests=dict(project='return [2,3,4,6]',form='return [4,6]',strength='return [3,4]',
                    pack='return {4:1,5:1,6:1}',symmetry='return {1:2,2:1,3:3}',presol='return [0]',
                    heur='return 1',sepa='return {}',branch='return rows[0][0]',trigger='return 1')
            tests['presol']='return [rows[0][0]]'
            r=dict(programs={k:'def propose(rows):\n    '+v for k,v in tests.items()})
            r['programs']['prop']='def propose(rows,rhs):\n    return []'
        t=SimpleNamespace(run=Path(tmp),state={'rounds':{'first':r},'design':d})
        print(check(prepare(t),'first',d['splits']['train'][-1]['params'])[3::4])
