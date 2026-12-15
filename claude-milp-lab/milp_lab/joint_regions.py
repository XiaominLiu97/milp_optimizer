"""Offline replication with denser local pairs. No gateway or holdout labels."""
import argparse
from pathlib import Path
import json

from .backend_tuning import instance
from .exact_recipes import compile_candidate, inspect_source
from .full_pipeline import ROOT, acquire_lock
from .joint_design import actions, plan, domains, permitted
from .joint_pipeline import Trial, accelerator, digest
from .storage import read_json, write_json
from .transfer_artifact import assemble_bundle, seal_bundle
from .solver_policy import compile_policy


def regional_plan(spec):
    design=plan()
    for key in ('training','validation','configuration_test','topology_test'):
        design[key]=[]
    for g in spec['regions']:
        for label,split,w,offset,chunk in [('a','training',0,-1,.0625),('b','training',1,1,.0625),
                                           ('v','validation',.37,0,.063),('x','configuration_test',.71,0,.0615)]:
            lo,hi=g['bw']
            low,high=g['latency']
            item=instance(g['name']+'-local-'+label,g['name'],size=g['size'],chunks=g['chunks'],
                          epochs=g['epochs']+offset,bandwidth=round(lo+(hi-lo)*w,5),latency=round(low+(high-low)*w))
            item['params']['TopologyParams']['chunk_size']=chunk
            design[split].append(item)
    holdout=dict(spec['topology_test'])
    design['topology_test'].append(instance('DGX2-local',holdout.pop('name'),**holdout))
    design.update(train_seeds=spec['train_seeds'],eval_seeds=spec['eval_seeds'],train_limit=spec['limits'][0],
                  eval_limit=spec['limits'][1],replication=True,finalists=1)
    return design


def replicate(source):
    from pyscipopt import Model
    spec=read_json(ROOT/'teams/joint-regions.json')
    design=regional_plan(spec)
    data=read_json(source/'search.json')
    freeze=read_json(source/'freeze.json')
    if any(digest(source/(k+'.json'))!=freeze[k] for k in ('search','plan')):
        raise ValueError('Source training plan or proposals changed')
    src=read_json(source/'plan.json')
    splits=('training','validation','configuration_test','topology_test')
    def signatures(d):
        return {json.dumps(item['params'],sort_keys=True) for k in splits for item in d[k]}
    if signatures(design)&signatures(src):raise ValueError('Duplicate inputs across experiments')
    team=read_json(source/'team.json')
    trial=Trial(Path('runs/joint'),team,design)
    run=trial.run
    try:
        trial.state['source']=source.name
        trial.state['agents']['report']=dict(status='skipped',summary='本地复验只输出程序统计，无 API 请求。')
        for key in team['nodes']:
            path=source/'agents'/key/'response.json'
            if key!='report' and path.exists():
                reply=read_json(path)
                trial.state['agents'][key]=dict(status='inherited',summary=reply['summary'])
        trial.event('本地复验','复用训练提案 '+source.name+'，不再调用 API')
        ranking=data['ranking']
        winner=min((p for p in data['profiles'] if p not in ('default','combine')),
                   key=lambda k:min(ranking['milp+'+k],ranking['ref+'+k]))
        params=data['profiles'][winner]
        if winner!='scores' and not permitted(params,domains()['combine']):
            raise ValueError('Unknown profile')
        portfolio=actions({'default':{},winner:params})
        trial.state.update(profiles=data['profiles'],ranking=ranking,finalists=['default',winner])
        write_json(run/'search.json',dict(profiles=data['profiles'],ranking=ranking,portfolio=portfolio,source=source.name))
        write_json(run/'regions.json',spec)
        project=ROOT/'examples/teccl_full_pipeline_v1'
        rules=inspect_source((project/'model.py').read_text(encoding='utf-8-sig'))['rules']
        recipes=[r['id'] for r in rules]
        if not all(read_json(source/'agents'/k/'response.json')['approve'] for k in ('review','milp')):
            raise ValueError('Missing review')
        candidate=compile_candidate(project,run/'compiled',recipes)
        bundle=assemble_bundle(project,candidate,run/'bundle',recipes)
        if winner=='scores':
            code=read_json(source/'agents/scores/response.json')['files'][0]['content']
            (bundle/'scores.py').write_text(compile_policy(code),encoding='utf8')
            seal_bundle(bundle)
        previous=read_json(ROOT/'teams/adaptive-active.json')
        old=ROOT/previous['bundle']
        if not previous['certified'] or digest(old/'manifest.json')!=previous['manifest_sha256']:
            raise ValueError('Comparator mismatch')
        write_json(run/'previous.json',previous)
        probe=Model()
        version=f'{probe.getMajorVersion()}.{probe.getMinorVersion()}.{probe.getTechVersion()}'
        probe.freeProb()
        trial.finish(accelerator(bundle),accelerator(old),portfolio,version)
        # UI-only link, created after all numerical work is complete.
        (source/'team-snapshot.js').write_text('window.teamSnapshot='+json.dumps(read_json(source/'state.json'))+';',encoding='utf8')
    except BaseException as exc:
        trial.state['status']='failed'
        trial.event('复验中断',str(exc)[:400])
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    args=parser.parse_args()
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:
        replicate(args.source)
    finally:
        lock.unlink(missing_ok=True)
