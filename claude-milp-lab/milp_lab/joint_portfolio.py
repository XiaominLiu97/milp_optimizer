"""Freeze the union of two training portfolios before new, independent tests."""
import argparse
import json
from pathlib import Path

from .backend_tuning import instance
from .exact_recipes import compile_candidate, inspect_source
from .full_pipeline import ROOT, acquire_lock
from .joint_pipeline import Trial, accelerator, digest
from .joint_design import plan, domains, permitted
from .storage import read_json, write_json
from .transfer_artifact import assemble_bundle


def holdouts():
    # Fresh cases. Change both horizon and cost parameters from the earlier tests.
    data=plan()
    data.update(training=[],validation=[],configuration_test=[],topology_test=[],
                regions=[],replication=True,train_seeds=[],eval_seeds=[17,31,53],eval_limit=12)
    for top,n,c,b1,b2,l1,l2 in [('Mesh',3,2,.977,1.088,360,640),
                                ('DGX1',1,2,1.177,1.387,455,720),
                                ('NDv2',1,1,1.197,1.365,142,380)]:
        for label,split,h,bw,lat,chunk in [('valid','validation',11,b1,l1,.061),
                                            ('fresh','configuration_test',13,b2,l2,.065)]:
            item=instance(f'{top}-{label}',top,size=n,chunks=c,epochs=h if top!='NDv2' else h-2,
                          bandwidth=bw,latency=lat)
            item['params']['TopologyParams']['chunk_size']=chunk
            data[split].append(item)
    data['configuration_test'].append(instance('Mesh-3c-fresh','Mesh',size=2,chunks=3,epochs=10,bandwidth=1.41,latency=48))
    data['topology_test'].append(instance('DGX2-fresh','DGX2',size=2,epochs=8,bandwidth=1.385,latency=184))
    return data


def pool(original,regional):
    design=holdouts()
    matrix=[]
    portfolio={}
    signatures=set()
    profiles={}
    for source in (original,regional):
        freeze=read_json(source/'freeze.json')
        if any(digest(source/(k+'.json'))!=freeze[k] for k in ('plan','search')):
            raise ValueError('Source configuration changed')
        cfg=read_json(source/'plan.json')
        search=read_json(source/'search.json')
        if cfg.get('regions') or search.get('source',original.name)!=original.name:
            raise ValueError('Incompatible sources')
        for split in ('training','validation','configuration_test','topology_test'):
            signatures.update(json.dumps(x['params'],sort_keys=True) for x in cfg[split])
        design['regions'].append(dict(source=source.name,training=cfg['training'],
                                      train_seeds=cfg['train_seeds'],portfolio=search['portfolio']))
        design['training']+=cfg['training']
        design['train_seeds']=sorted(set(design['train_seeds']+cfg['train_seeds']))
        for key,a in search['portfolio'].items():
            if a['callback']:
                raise ValueError('Pooling supports parameter portfolios only')
            if a['settings'] and not permitted(a['settings'],domains()['combine']):
                raise ValueError('Invalid setting')
            if key in portfolio and portfolio[key]!=a:raise ValueError('Conflicting action')
            portfolio[key]=a
        profiles.update(search['profiles'])
        selector=read_json(source/'bundle/policy.json')['selector']
        if digest(source/'bundle/manifest.json')!=freeze['manifest']:raise ValueError('Changed source')
        if digest(source/'bundle/policy.json')!=read_json(source/'bundle/manifest.json')['sha256']['policy.json']:
            raise ValueError('Changed source selector')
        with (source/'measurements.jsonl').open(encoding='utf8') as f:
            # The training prefix ends at the pre-holdout freeze boundary.
            rows=[]
            for line in f:
                r=json.loads(line)
                if r['stage']=='refine':rows.append(dict(r,source_run=source.name))
                if len(rows)==freeze['training_count']:break
        from .joint_design import fit
        if fit(rows,cfg,search['portfolio'],selector['solver_version'])!=selector:
            raise ValueError('Training evidence differs from source snapshot')
        matrix+=rows
    if len({i['id'] for i in design['training']})!=len(design['training']):raise ValueError('Duplicate training IDs')
    for split in ('validation','configuration_test','topology_test'):
        for item in design[split]:
            if json.dumps(item['params'],sort_keys=True) in signatures:raise ValueError('Reused holdout')
    return design,matrix,portfolio,profiles


def run(original,regional):
    from pyscipopt import Model
    design,rows,portfolio,profiles=pool(original,regional)
    trial=Trial(Path('runs/joint'),read_json(original/'team.json'),design)
    target=trial.run
    try:
        trial.state.update(source=original.name,profiles=profiles,ranking=read_json(original/'search.json')['ranking'],
                           finalists=[k for k in profiles if k=='default' or 'milp+'+k in portfolio])
        for key in trial.team['nodes']:
            if key=='report':
                trial.state['agents'][key]=dict(status='skipped',summary='本地合并冻结，采用程序统计。')
                continue
            path=original/'agents'/key/'response.json'
            if key in ('milp','review') and not path.exists():raise ValueError('Missing review')
            if path.exists():
                reply=read_json(path)
                if key in ('milp','review') and not reply['approve']:raise ValueError('Unapproved formulation')
                trial.state['agents'][key]=dict(status='inherited',summary=reply['summary'])
        trial.event('合并训练策略','保留两个局部选择器的原有阈值和证据，独立评测')
        write_json(target/'search.json',dict(profiles=profiles,portfolio=portfolio,sources=[original.name,regional.name]))
        project=ROOT/'examples/teccl_full_pipeline_v1'
        recipes=[r['id'] for r in inspect_source((project/'model.py').read_text(encoding='utf-8-sig'))['rules']]
        candidate=compile_candidate(project,target/'compiled',recipes)
        bundle=assemble_bundle(project,candidate,target/'bundle',recipes)
        for root in (original,regional):
            for key in ('reference/model.py','candidate/model.py','candidate/mapping.py'):
                if digest(root/'bundle'/key)!=digest(bundle/key):raise ValueError('Model mismatch')
        previous=read_json(ROOT/'teams/adaptive-active.json')
        old=ROOT/previous['bundle']
        if not previous['certified'] or digest(old/'manifest.json')!=previous['manifest_sha256']:
            raise ValueError('Comparator mismatch')
        write_json(target/'previous.json',previous)
        probe=Model()
        version=f'{probe.getMajorVersion()}.{probe.getMinorVersion()}.{probe.getTechVersion()}'
        probe.freeProb()
        if any(read_json(root/'bundle/policy.json')['selector']['solver_version']!=version for root in (original,regional)):
            raise ValueError('SCIP version mismatch')
        trial.finish(accelerator(bundle),accelerator(old),portfolio,version,rows)
        (original/'team-snapshot.js').write_text('window.teamSnapshot='+json.dumps(read_json(original/'state.json'))+';',encoding='utf8')
    except BaseException as exc:
        trial.state['status']='failed'
        trial.event('合并中断',str(exc)[:400])
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('original',type=Path)
    parser.add_argument('regional',type=Path)
    args=parser.parse_args()
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:
        run(args.original,args.regional)
    finally:
        lock.unlink(missing_ok=True)
