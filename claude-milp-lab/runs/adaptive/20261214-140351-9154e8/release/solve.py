"""Standalone frozen solver entry point. The release contains engine/ and decision.json."""
import argparse,hashlib,json,sys
from pathlib import Path
from time import perf_counter

def main():
    parser=argparse.ArgumentParser(description='One-shot PAPER AllGather with frozen backend')
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--time-limit',type=float,default=30)
    parser.add_argument('--seed',type=int,default=0)
    parser.add_argument('--mode',choices=('auto','fixed','experimental','open'),default='auto')
    args=parser.parse_args()
    root=Path(__file__).resolve().parent
    engine=root/'engine'
    decision=json.loads((root/'decision.json').read_text(encoding='utf8'))
    if hashlib.sha256((engine/'manifest.json').read_bytes()).hexdigest()!=decision['manifest']:
        raise ValueError('Engine mismatch')
    sys.path.insert(0,str(engine))
    from solve import Accelerator,features,read,write,validate
    p=read(args.input)
    a=Accelerator(engine)
    started=perf_counter()
    validate(p,a.schema)
    meta=a.module.describe(p)
    v=features(meta,p)
    if (v['objective']!=3 or v['symmetry'] or v['one_less_epoch'] or v['nodes']-v['switches']<2
            or not v['switch_copy'] or v['switch_to_gpu_link_on']
            or any(row[i]>0 for i,row in enumerate(meta['capacity']))):
        raise ValueError('Outside one-shot PAPER inventory domain')
    if not a.selector_version_ok:raise ValueError('SCIP version mismatch')
    settings,_=a.choose_settings(v)
    if args.mode=='open' and decision['generation']+'_open' not in a.policy['generations']:
        raise ValueError('No unguarded control in this release')
    eligible=[meta['topology'],v['chunks'],v['epochs']] in decision.get('shapes',[])
    use=args.mode in ('experimental','open') or (args.mode=='auto' and decision['promote']
       and (eligible if 'shapes' in decision else (meta['topology'] in decision['topologies'] and 1<=v['chunks']<=8 and 9<=v['epochs']<=15)))
    name=decision['arm'] if use else 'fixed'
    generation=decision['generation']+('_open' if args.mode=='open' else '')
    action=dict(profile=name,generation=generation,formulation='inventory',
                operators=decision.get('operators',name.split('+')) if use else [],settings=settings)
    result,_=a.solve(p,args.time_limit,args.seed,warm_start='off',experiment=action)
    result['one_shot_seconds']=perf_counter()-started
    result['policy_reason']='frozen_backend_'+args.mode
    if result['verification_errors'] or (result['objective'] is not None and not result['feasible']):
        raise ValueError('Original model verification failed')
    write(args.output,result)
    print(json.dumps({k:result[k] for k in ('selection','status','feasible','objective','nodes','one_shot_seconds')}))

if __name__=='__main__':main()
