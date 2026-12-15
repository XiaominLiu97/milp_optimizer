"""Pair the previous SCIP bundle with a cache-disabled production session on distinct new inputs."""
import argparse
from copy import deepcopy
import importlib.util
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from milp_lab.worker import verify_solution


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path/"solve.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def timed(fn, *args, **kwargs):
    start = time.perf_counter()
    value = fn(*args, **kwargs)
    return value, 1000*(time.perf_counter()-start)


def qualified(r):
    return (r["status"] == "optimal" and r["feasible"] and not r.get("error")
            and not r.get("verification_errors") and r["gap"] == 0)


def bench(old_path, new_path, output, repetitions=3, limit=20):
    old, new = load(old_path,"previous_bundle"), load(new_path,"new_bundle")
    template = json.loads((ROOT/"examples/teccl_allgather/params.json").read_text())
    # Fixed cases, distinct from the original six tuning/validation/test parameter sets.
    cases = [(1,7,1),(2,8,1),(3,6,1),(3,8,1),(4,7,1),(4,9,1),(1,7,2)]
    session, start_ms = timed(new.open_session,max_entries=0,use_specialization=True)
    report = {"repetitions":repetitions,"time_limit":limit,"session_open_ms":start_ms,
              "target":100,"inputs":[], "comparison":"previous exported Python solve vs persistent no-cache specialized Python API, returns full variable map"}
    try:
        for chunks, horizon, multiplier in cases:
            p = deepcopy(template)
            p["InstanceParams"].update(num_chunks=chunks, num_epochs=horizon, epoch_multiplier=multiplier)
            rs = []
            for rep in range(repetitions):
                group = {}
                order = ("old","new") if (rep+len(report["inputs"]))%2==0 else ("new","old")
                for key in order:
                    fn = old.solve if key=="old" else session.solve
                    r, ms = timed(fn,p,time_limit=limit)
                    group[key] = {"ms":ms, "status":r["status"], "verified_optimal":qualified(r),
                        "objective":r.get("objective"), "vars":r.get("n_vars"),"nodes":r.get("n_nodes"),
                        "backend":r.get("solver_backend","SCIP"), "inner_solve_ms":1000*r.get("solve_time",0),
                        "mapped_count":len(r.get("mapped_solution",{}))}
                    if key=="new" and rep==0:
                        check, audit_ms = timed(verify_solution,new_path/"reference",p,r["mapped_solution"],r["objective"],r["objective_sense"])
                        group["independent_original_scip_check"]={"ms":audit_ms,"passed":check[0],"objective":check[1]}
                rs.append(group)
            certified = (all(g[k]["verified_optimal"] for g in rs for k in ("old","new")) and
                         all(g["old"]["objective"]==g["new"]["objective"] and g["old"]["mapped_count"]==g["new"]["mapped_count"] for g in rs) and
                         rs[0]["independent_original_scip_check"]["passed"])
            old_ms, new_ms = [statistics.median(g[k]["ms"] for g in rs) for k in ("old","new")]
            row = {"chunks":chunks,"epochs":horizon,"epoch_multiplier":multiplier,"old_ms":old_ms,"new_ms":new_ms,
                   "speedup":old_ms/new_ms if certified else None,"backend":rs[0]["new"]["backend"],"checked":certified,"runs":rs}
            report["inputs"].append(row)
            print((chunks,horizon,multiplier),round(old_ms,2),round(new_ms,3),row["speedup"],row["backend"],flush=True)
        report["cache"]=session.cache_info()
    finally:
        session.close()
    eligible = [r for r in report["inputs"] if r["backend"]=="teccl_mesh_exact"]
    speeds=[r["speedup"] for r in eligible if r["speedup"]]
    report["family"]={"all_verified":len(speeds)==len(eligible)==6,"geomean":statistics.geometric_mean(speeds) if speeds else None,
                      "minimum":min(speeds) if speeds else None,"all_meet_100x":len(speeds)==6 and min(speeds)>=100}
    # Fresh interpreter and CLI I/O measured separately, including module import, integrity checks and result serialization.
    with tempfile.TemporaryDirectory() as t:
        inp, out = Path(t)/"params.json", Path(t)/"result.json"
        p = deepcopy(template)
        p["InstanceParams"].update(num_chunks=2,num_epochs=8)
        inp.write_text(json.dumps(p))
        cli=[]
        for i in range(repetitions):
            group={}
            for k in (("old","new") if i%2==0 else ("new","old")):
                cmd=[sys.executable,str((old_path if k=="old" else new_path)/"solve.py"),"--params",str(inp),"--output",str(out),"--time-limit",str(limit)]
                if k=="new": cmd.append("--specialized")
                _, ms = timed(subprocess.run,cmd,check=True,capture_output=True,timeout=limit+75)
                r=json.loads(out.read_text())
                group[k]={"ms":ms,"verified_optimal":qualified(r),"objective":r.get("objective")}
            cli.append(group)
        comparable = all(all(g[k]["verified_optimal"] for k in ("old","new")) and g["old"]["objective"]==g["new"]["objective"] for g in cli)
        report["cold_cli"]={"case":[2,8,1],"runs":cli,"old_ms":statistics.median(g["old"]["ms"] for g in cli),
                            "new_ms":statistics.median(g["new"]["ms"] for g in cli),"comparable":comparable}
        v=report["cold_cli"]; v["speedup"]=v["old_ms"]/v["new_ms"] if comparable else None
    output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    if not report["family"]["all_verified"] or not all(r["checked"] for r in report["inputs"]) or report["cache"]["hits"] or not comparable:
        raise SystemExit("One or more correctness or comparison checks failed")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--old",type=Path,required=True); p.add_argument("--new",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True); p.add_argument("--repetitions",type=int,default=3)
    a=p.parse_args()
    if a.repetitions < 1: p.error("repetitions must be positive")
    bench(a.old.resolve(),a.new.resolve(),a.output.resolve(),a.repetitions)
