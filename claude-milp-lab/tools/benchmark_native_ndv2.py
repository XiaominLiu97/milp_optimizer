"""Run one side of a preregistered training-only native SCIP comparison."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

root=Path.cwd()
sys.path.insert(0,str(root))
from milp_lab.runner import run_instance
from milp_lab.storage import fingerprint
p=argparse.ArgumentParser()
p.add_argument("--candidate",type=Path,required=True)
p.add_argument("--output",type=Path,required=True)
p.add_argument("--limit",type=float,default=30)
p.add_argument("--seed",type=int,default=0)
p.add_argument("--split",choices=["train","regression"],default="train")
a=p.parse_args()
ref=root/"examples/teccl_allgather_ndv2"
assert not a.output.exists()
cases=json.loads((ref/"instances.v1.json").read_text())["train"] if a.split=="train" else [json.loads((ref/"regression_infeasible.json").read_text())["instance"]]
d={"split":a.split,"time_limit":a.limit,"gap_limit":0,"seed":a.seed,"reference":fingerprint(ref),"candidate":fingerprint(a.candidate),"rows":[]}
a.output.parent.mkdir(parents=True,exist_ok=True)
for case in cases:
    t=time.perf_counter()
    r=run_instance(a.candidate,ref,case["params"],time_limit=a.limit,gap_limit=0,seed=a.seed,timeout_seconds=a.limit+90)
    row={k:v for k,v in r.items() if k not in ("solution","mapped_solution")}
    row.update(id=case["id"],external_wall_time=time.perf_counter()-t,
               original_var_values_checked=len(r.get("mapped_solution",{})),
               params_sha256=hashlib.sha256(json.dumps(case["params"],sort_keys=True).encode()).hexdigest())
    d["rows"].append(row)
    print(row["id"],row["status"],row.get("objective"),row.get("gap"),row.get("n_vars"),row.get("n_cons"),row.get("process_wall_time"),flush=True)
    a.output.write_text(json.dumps(d,indent=2,allow_nan=False)+"\n")
