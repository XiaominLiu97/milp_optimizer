"""Audit the feature selector and its held-out execution, without optimization."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.scip_selector import fit_selector,choose_profile,scenario_features
from milp_lab.storage import read_json,write_json
from tools.benchmark_adaptive_backend import summarize,calibration_gate,validation_gate


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser();p.add_argument('run',type=Path);a=p.parse_args();root=a.run
    data=read_json(root/'training.json');protocol=read_json(root/'plan.json');freeze=read_json(root/'freeze.json')
    trained=fit_selector(data['rows'],data['instances'],data['profiles'])
    selector=read_json(root/'selector.json');trained['solver_version']=selector['solver_version'];assert trained==selector
    assert len(data['rows'])==192 and all(r['stage']=='refine' for r in data['rows'])
    for file,key in [('training.json','training_sha256'),('selector.json','selector_sha256'),('plan.json','plan_sha256')]:assert sha(root/file)==freeze[key]
    manifest=root/'accelerator/manifest.json';assert sha(manifest)==freeze['manifest_sha256']
    for relative,value in read_json(manifest)['sha256'].items():assert sha(manifest.parent/relative)==value
    assert read_json(manifest.parent/'policy.json')['selector']==selector
    rows=[json.loads(line) for line in (root/'measurements.jsonl').read_text().splitlines()]
    stages=('calibration','validation','topology_test','configuration_test')
    keys=[(r['stage'],r['instance_id'],r['seed'],r['arm']) for r in rows]
    expected=set()
    for stage in stages:
        seeds=protocol['calibration_seeds'] if stage=='calibration' else protocol['evaluation_seeds']
        expected.update((stage,c['id'],seed,arm) for c in protocol[stage] for seed in seeds for arm in ('default','adaptive'))
    assert len(keys)==len(set(keys)) and set(keys)==expected
    assert [stages.index(r['stage']) for r in rows]==sorted(stages.index(r['stage']) for r in rows)
    families=[{c['params']['TopologyParams']['name'] for c in cs} for cs in
              (data['instances'],protocol['validation'],protocol['topology_test'])]
    assert not (families[0]&families[1] or families[0]&families[2] or families[1]&families[2])
    lookup={c['id']:c for stage in stages for c in protocol[stage]};routing=read_json(root/'routing-plan.json')
    for r in rows:
        vector=scenario_features(r['effective_topology'],lookup[r['instance_id']]['params'])
        assert vector==r['features']
        if r['arm']=='adaptive':
            choice=choose_profile(selector,vector)
            assert choice==r['selection']==routing[r['instance_id']]
            assert choice['settings']==r['settings']
        else:assert r['settings']=={}
        assert not r['verification_errors'] and r['warm_start']['policy']=='off'
        if r['status']=='optimal':assert r['feasible'] and abs(r['gap'])<1e-9
    summary=read_json(root/'summary.json');replay={s:summarize(rows,s) for s in stages}
    assert json.loads(json.dumps(replay))==summary['comparisons']
    assert all(not s['quality_mismatches'] for s in replay.values())
    cal=calibration_gate(replay['calibration'],protocol['calibration_gate'])
    val=validation_gate(replay['validation'],protocol['validation_gate'])
    assert cal==summary['calibration_gate'] and val==summary['validation_gate']
    assert (cal['accepted'] and val['accepted'])==summary['certified']
    assert read_json(root/'release-before-test.json')['certified']==summary['certified']
    result={'passed':True,'measurements':len(rows),'statuses':dict(Counter(r['status'] for r in rows)),
        'training_only_fit_reproduced':True,'every_route_reproduced_from_features':True,'complete_matrix':True,
        'frozen_artifact_unchanged':True,'no_completed_quality_mismatches':True,'certified':summary['certified']}
    write_json(root/'audit.json',result);print(json.dumps(result))


if __name__=='__main__':main()
