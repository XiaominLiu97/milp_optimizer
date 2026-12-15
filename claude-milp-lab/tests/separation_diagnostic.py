"""Fixed post-training diagnostic, no effect on frozen selection or performance."""
import sys
from pathlib import Path
from milp_lab.evolution_study import accelerator,action,SOURCE,instance,read_json,write_json,load_module
from milp_lab.backend_tuning import same_quality

def check(run):
    prior=accelerator(SOURCE/'bundle')
    engine=accelerator(run/'bundle')
    rounds={g:read_json(run/(g+'.json')) for g in ('seed','mutant')}
    rows=[]
    for top,n,ch,h,b,l,seed in [('Mesh',3,2,10,.94,167,2),('Mesh',3,2,11,1.06,170,0),('Mesh',3,2,10,.96,171,2)]:
        p=instance('diagnostic',top,size=n,chunks=ch,epochs=h,bandwidth=b,latency=l)['params']
        base,_=prior.solve(p,10,seed,mode='original',warm_start='off')
        for form in ['reference','inventory']:
            for gen in rounds:
                k=gen+'.sepa'
                a=action(k,rounds)
                a.update(settings={},formulation=form)
                y,_=engine.solve(p,10,seed,warm_start='off',experiment=a)
                stats=y['operator_stats']['sepa']
                record=dict(params=p,seed=seed,model=form,generation=gen,control=base['status'],objective=y['objective'],
                    baseline=base['objective'],status=y['status'],same_quality=same_quality(base,y),stats=stats)
                rows.append(record)
                print(form,gen,record['same_quality'],stats,flush=True)
                if not record['same_quality'] or stats['errors']:raise ValueError('Unverified diagnostic')
    write_json(run/'separation-diagnostic.json',rows)

if __name__=='__main__':check(Path(sys.argv[1]))
