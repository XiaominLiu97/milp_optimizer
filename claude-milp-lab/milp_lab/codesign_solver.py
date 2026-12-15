"""Standalone frozen solver entry point. The release contains engine/ and decision.json."""
import argparse,hashlib,json,sys
from pathlib import Path
from time import perf_counter

def main():
    parser=argparse.ArgumentParser(description='One-shot PAPER AllGather with V7 joint design')
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--time-limit',type=float,default=30)
    parser.add_argument('--seed',type=int,default=0)
    parser.add_argument('--mode',choices=('auto','fixed','milp','scip','joint'),default='auto')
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
    eligible=not v['switches'] and [meta['topology'],v['chunks'],v['epochs']] in decision.get('shapes',[])
    name=('joint' if decision['promote'] and eligible else 'fixed') if args.mode=='auto' else args.mode
    if name!='fixed' and v['switches']:raise ValueError('Research modes require a pure GPU graph')
    action=dict(profile=name,generation=decision['generation'],formulation='inventory',
                operators=decision['operators'] if name in ('joint','scip') else [],settings=settings,
                codesign=name in ('joint','milp'))
    result,_=a.solve(p,args.time_limit,args.seed,warm_start='off',experiment=action)
    result['one_shot_seconds']=perf_counter()-started
    result['policy_reason']='frozen_v7_'+args.mode
    if any(v['errors'] for v in result['operator_stats'].values()):raise ValueError('Plugin failed')
    if result['verification_errors'] or (result['objective'] is not None and not result['feasible']):
        raise ValueError('Original model verification failed')
    write(args.output,result)
    print(json.dumps({k:result[k] for k in ('selection','status','feasible','objective','nodes','one_shot_seconds')}))

if __name__=='__main__':main()
