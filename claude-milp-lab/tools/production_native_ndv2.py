"""Time the actual two exported Python entrypoints on a frozen NDv2 holdout case."""
import argparse
import importlib.util
import json
from pathlib import Path
import time

root=Path(__file__).resolve().parents[1]
def bench(release,work):
    case=json.loads((root/"examples/teccl_allgather_ndv2/instances.v1.json").read_text())["test"][-1]
    results={"id":case["id"],"scip_limit_s":30,"seed":0,"metric":"Python solve(params) call including release checks, startup, build, solve and original validation",
             "cache":False}
    for name in ("optimized","bundle"):
        path=release/name
        assert not json.loads((path/"manifest.json").read_text()).get("specialization_module")
        spec=importlib.util.spec_from_file_location("native_ndv2_"+name,path/"solve.py")
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        start=time.perf_counter();r=module.solve(case["params"],time_limit=30); elapsed=time.perf_counter()-start
        results[name]={k:r.get(k) for k in ("status","objective","original_objective","dual_bound","gap","feasible","verification_errors","n_vars","n_cons","n_nodes","solve_time")}
        results[name].update(seconds=elapsed,mapped_vars=len(r.get("mapped_solution",{})),backend="SCIP")
        print(name,results[name],flush=True)
    a,b=results["bundle"],results["optimized"]
    assert b["status"]=="optimal" and b["feasible"] and not b["verification_errors"]
    assert a["status"] in ("optimal","timelimit") and not a["verification_errors"]
    assert (not a["feasible"] or b["objective"]<=a["objective"]+1e-6)
    if a["status"]=="optimal":
        assert abs(a["objective"]-b["objective"])<1e-6
        results["speedup"]=a["seconds"]/b["seconds"]
    else:
        results["speedup"]=None
        results["lower_bound_time_to_optimality"]=30/b["seconds"]
    with (work/"production-holdout.json").open("x") as f: json.dump(results,f,indent=2)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("release",type=Path);p.add_argument("work",type=Path)
    a=p.parse_args();bench(a.release,a.work)
