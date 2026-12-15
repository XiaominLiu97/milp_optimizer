"""Same-machine exact SCIP benchmark; run each variant in a fresh process."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

p = argparse.ArgumentParser()
p.add_argument('--baseline', action='store_true')
p.add_argument('--input', default='scip_inputs/ndv2_upstream_slow.json')
p.add_argument('--output', required=True)
p.add_argument('--seed', type=int, default=0)
p.add_argument('--profile', choices=['default', 'feasibility', 'fastpresolve', 'nosymmetry'], default='default')
a = p.parse_args()
root = Path(__file__).resolve().parent
if a.baseline:
    sys.path.insert(0, str(root / 'tmp/exact_perf_baseline'))
from teccl.scip_backend import Model
from teccl.__main__ import main

out = Path(a.output)
out.parent.mkdir(parents=True, exist_ok=True)
config = json.loads(Path(a.input).read_text())
config['InstanceParams']['schedule_output_file'] = str(out.with_suffix('.schedule.json'))
inp = out.with_suffix('.input.json')
inp.write_text(json.dumps(config))
os.environ.pop('TECCL_SCIP_OUTPUT', None)
rows = []
original = Model.optimize
def optimize(self):
    from pyscipopt import SCIP_PARAMEMPHASIS, SCIP_PARAMSETTING
    if a.profile == 'feasibility':
        self.scip.setEmphasis(SCIP_PARAMEMPHASIS.FEASIBILITY, quiet=True)
    elif a.profile == 'fastpresolve':
        self.scip.setPresolve(SCIP_PARAMSETTING.FAST)
    elif a.profile == 'nosymmetry':
        self.scip.setIntParam('misc/usesymmetry', 0)
    self.scip.setIntParam('randomization/randomseedshift', a.seed)
    nv, nc = self.scip.getNVars(), self.scip.getNConss()
    original(self)
    sol = self.scip.getBestSol()
    rows.append(dict(status=str(self.scip.getStatus()), seconds=self.scip.getSolvingTime(),
                     variables=nv, constraints=nc, nodes=self.scip.getNNodes(),
                     objective=self.ObjVal if sol is not None else None,
                     dual=self.ObjBound, gap=self.scip.getGap() if sol is not None else None,
                     valid=self.scip.checkSol(sol, original=True, completely=True) if sol is not None else None))
    print(rows[-1], flush=True)
Model.optimize = optimize
sys.argv = ['teccl', 'solve', '-i', str(inp)]
start = time.perf_counter()
error = None
try:
    main()
except Exception as exc:
    error = repr(exc)
result = dict(baseline=a.baseline, seed=a.seed, profile=a.profile, input=a.input, rows=rows,
              wall_seconds=time.perf_counter()-start, solve_seconds=sum(r['seconds'] for r in rows), error=error)
out.write_text(json.dumps(result, indent=2))
assert error is None, error
assert all(r['valid'] is not False for r in rows)
