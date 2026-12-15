"""Build all frozen inputs; solve TRAIN only, without sending any API request."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from milp_lab.orchestrator import load_project
from milp_lab.dataset_split import validate_protocol
from milp_lab.worker import build_model
from milp_lab.runner import run_instance
from milp_lab.storage import write_json

project=ROOT/'examples/teccl_topology_split_v1'
instances=load_project(project)
result=dict(protocol=validate_protocol(project,instances),mode='build check; only training is solved; no API calls',builds=[])
for split,rows in instances.items():
    for row in rows:
        model=build_model(project,row['params'])
        result['builds'].append(dict(id=row['id'],split=split,variables=model.getNVars(),constraints=model.getNConss()))
        model.freeProb()
        print('built',row['id'],flush=True)
row=run_instance(project,project,instances['train'][0]['params'],time_limit=30,gap_limit=0,seed=0)
assert row['status']=='optimal' and row['feasible'] and not row.get('verification_errors')
result['train_smoke']={k:row.get(k) for k in ('status','objective','feasible','solve_time','verification_errors')}
write_json(ROOT/'runs/topology-dataset-check/checks.json',result)
print('Nine builds passed; training smoke optimal; validation/test were not solved',flush=True)
