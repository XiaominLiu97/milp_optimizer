"""Replay selection and audit the frozen exact-solver experiment without solving."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.backend_tuning import compare,score,combinations
from milp_lab.storage import read_json,write_json
from milp_lab.worker import validate_settings


def main():
    p=argparse.ArgumentParser();p.add_argument('run',type=Path);a=p.parse_args();root=a.run
    plan=read_json(root/'plan.json');profiles=read_json(root/'search-space.json')
    summary=read_json(root/'summary.json');freeze=read_json(root/'freeze.json')
    rows=[json.loads(line) for line in (root/'measurements.jsonl').read_text().splitlines()]
    def subset(stage,name):return [r for r in rows if r['stage']==stage and r['profile']==name]
    keys=[(r['stage'],r['instance_id'],r['seed'],r['profile']) for r in rows]
    assert len(keys)==len(set(keys)),'Duplicate measurements'
    manifest=root/'accelerator/manifest.json'
    assert hashlib.sha256(manifest.read_bytes()).hexdigest()==freeze['manifest_sha256']
    assert hashlib.sha256((root/'plan.json').read_bytes()).hexdigest()==freeze['plan_sha256']
    for relative,digest in read_json(manifest)['sha256'].items():
        assert hashlib.sha256((manifest.parent/relative).read_bytes()).hexdigest()==digest,relative
    groups=[{c['params']['TopologyParams']['name'] for c in plan[split]} for split in ('training','validation','topology_test')]
    assert not (groups[0]&groups[1] or groups[0]&groups[2] or groups[1]&groups[2])
    for r in rows:
        assert r['settings']==profiles[r['profile']]
        validate_settings(r['settings'])
        assert r['mode']=='optimized_cold' and r['warm_start']['policy']=='off' and not r['warm_start']['accepted']
        assert not r['verification_errors'],r
        if r['status']=='optimal':assert r['feasible'] and abs(r['gap'])<1e-9
    stages=['screen','refine','validation','topology_test','configuration_test']
    assert [stages.index(r['stage']) for r in rows]==sorted(stages.index(r['stage']) for r in rows)
    initial=plan['profiles']
    ranked=sorted(initial,key=lambda n:(score(subset('screen',n),plan['screen_limit']),n))
    assert profiles=={**initial,**combinations(ranked,initial)}
    ranked=sorted(profiles,key=lambda n:(score(subset('screen',n),plan['screen_limit']),n))
    finalists=[n for n in ranked if n!='default'][:plan['finalist_count']]
    assert finalists==read_json(root/'screen-selection.json')['finalists']
    candidate=min(finalists,key=lambda n:(score(subset('refine',n),plan['refine_limit']),n))
    assert candidate==summary['challenger']==freeze['challenger']
    expected={('screen',i,plan['screen_seed'],n) for i in plan['screen_ids'] for n in profiles}
    expected.update(('refine',c['id'],seed,n) for c in plan['training'] for seed in plan['refine_seeds'] for n in ['default']+finalists)
    for stage in stages[2:]:
        expected.update((stage,c['id'],seed,n) for c in plan[stage] for seed in plan['evaluation_seeds'] for n in ['default',candidate])
    assert set(keys)==expected,'Incomplete measurement matrix'
    replay={}
    for label,stage in [('training','refine'),('validation','validation'),('topology_test','topology_test'),('configuration_test','configuration_test')]:
        replay[label]=compare(subset(stage,'default'),subset(stage,candidate),plan['gate'])
        # JSON roundtrip converts tuple keys in diagnostics to lists.
        assert json.loads(json.dumps(replay[label]))==summary['comparisons'][label]
        assert not replay[label]['quality_mismatches']
    policy=read_json(manifest.parent/'policy.json')
    certified=replay['training']['accepted'] and replay['validation']['accepted']
    assert policy['settings']==(profiles[candidate] if certified else {})
    result={'passed':True,'measurements':len(rows),'statuses':dict(Counter(r['status'] for r in rows)),
            'unique_complete_matrix':True,'selection_replayed_from_training_only':True,
            'manifest_and_plan_verified':True,'no_warm_starts':True,'no_verification_errors':True,
            'no_completed_quality_mismatches':True,'certified':certified,
            'training_finalists':{n:compare(subset('refine','default'),subset('refine',n),plan['gate']) for n in finalists}}
    write_json(root/'audit.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='training_finalists'},ensure_ascii=False))


if __name__=='__main__':main()
