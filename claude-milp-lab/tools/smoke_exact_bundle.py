"""Exercise the exported default SCIP path without a gateway or an agent."""
import argparse
import importlib.util
import json
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument('run',type=Path)
a = p.parse_args()
run = a.run.resolve()
spec = importlib.util.spec_from_file_location('exact_bundle_smoke',run/'bundle/solve.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
instances = json.loads((run/'instances.json').read_text())
params = instances['train'][0]['params']
result = module.solve(params,time_limit=30)
assert result['status'] == 'optimal' and result['feasible']
assert abs(result['objective']+36600) < 1e-6
summary = {k:result.get(k) for k in ('status','objective','feasible','gap','solve_time','verification_errors')}
summary['mode'] = 'exported default SCIP path; no API calls'
(run/'bundle-smoke.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary))
