"""Post-run integration audit; never rewrites the frozen live release or its holdout."""
import argparse
import copy
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from milp_lab.storage import copy_candidate, fingerprint, read_json, write_json
from milp_lab.worker import build_model, load_module
from milp_lab.runner import run_instance

p = argparse.ArgumentParser()
p.add_argument('run', type=Path)
a = p.parse_args()
run = a.run.resolve()
release = read_json(run/'release.json')
original = run/'candidates'/release['selection_before_holdout']
reference = run/'reference'
out = ROOT/'runs/exact-team-audit'/run.name
candidate = out/'candidate'
if out.exists():
    raise FileExistsError('Audit is immutable; do not overwrite observations')
copy_candidate(original, candidate)
mapping = (candidate/'mapping.py').read_text()
assert 'return [0] if chassis > 1 else []' in mapping
mapping = mapping.replace('return [0] if chassis > 1 else []', 'return [0]')
mapping = mapping.replace('NDv2 has node 0 only when\nchassis > 1', 'NDv2 has switch node 0 for every supported chassis count')
(candidate/'mapping.py').write_text(mapping)
record = dict(source_run=run.name, source_hashes=fingerprint(original),
              candidate_hashes=fingerprint(candidate),
              mode='Codex post-run integration correction; NOT a new LLM discovery or accepted release',
              correction='NDv2 construct_topology sets switch 0 for chassis=1 as well; skip nonexistent no-copy switch auxiliaries',
              live_release_unchanged=True, structural=[], numerical=[])
write_json(out/'audit.json', record)

def params(name='NDv2', chassis=1, copy_switch=True, symmetry=False, objective=3, horizon=2):
    return {'TopologyParams':dict(name=name,chassis=chassis,chunk_size=.0625,side_length=2),
            'InstanceParams':dict(collective=1,num_chunks=1,num_epochs=horizon,
                objective_type=objective,solution_method=1,epoch_type=2,
                switch_copy=copy_switch,symmetry=symmetry,switch_to_gpu_link_on=False)}

def name_audit(path, inp):
    before = build_model(reference, inp)
    after = build_model(path, inp)
    try:
        names = {v.name for v in before.getVars(transformed=False)}
        values = {v.name:0.0 for v in after.getVars(transformed=False)}
        mapped = load_module(path/'mapping.py').map_solution(inp, values)
        return dict(missing=len(names-set(mapped)), extra=len(set(mapped)-names))
    finally:
        before.freeProb()
        after.freeProb()

record['reproduced_live_mapping_defect'] = name_audit(original, params(copy_switch=False))
assert record['reproduced_live_mapping_defect']['extra'] > 0
cases = [params(chassis=c,copy_switch=b) for c in range(1,5) for b in (False,True)]
cases += [params('DGX2',2,b,s) for b in (False,True) for s in (False,True)]
cases += [params('Mesh',objective=obj) for obj in (1,2,3)]
cases += [params('DGX1'),params(chassis=2,symmetry=True)]
for inp in cases:
    result = name_audit(candidate, inp)
    record['structural'].append(dict(params=inp,**result))
    write_json(out/'audit.json', record)
    assert result == dict(missing=0,extra=0), (inp,result)
print(f"Structural name coverage: {len(cases)} passed; live defect reproduced",flush=True)

checks = [('ndv2-ch1-no-copy',params(copy_switch=False,horizon=8)),
          ('mesh-obj1',params('Mesh',objective=1,horizon=5)),
          ('mesh-obj2',params('Mesh',objective=2,horizon=5)),
          ('ndv2-infeasible',read_json(ROOT/'examples/teccl_exact_team_v3/regression.json')['instance']['params'])]
for label,inp in checks:
    pair = dict(id=label,params=copy.deepcopy(inp))
    for role,path in [('baseline',reference),('candidate',candidate)]:
        result = run_instance(path,reference,inp,time_limit=30,gap_limit=0,seed=0,timeout_seconds=75)
        pair[role] = {k:v for k,v in result.items() if k not in {'solution','mapped_solution','stdout','stderr','scip_log','ldst_parameter_catalog'}}
        assert not result.get('error') and not result.get('verification_errors'), (label,role,pair[role])
        print(label,role,result['status'],result.get('solve_time'),flush=True)
    assert pair['baseline']['status'] == pair['candidate']['status']
    if pair['baseline']['status'] == 'optimal':
        assert abs(pair['baseline']['objective']-pair['candidate']['objective']) < 1e-6
    else:
        assert pair['baseline']['status'] == 'infeasible'
    record['numerical'].append(pair)
    write_json(out/'audit.json',record)
record['passed'] = True
write_json(out/'audit.json',record)
print('Post-run audit passed; original live release decision remains unchanged')
