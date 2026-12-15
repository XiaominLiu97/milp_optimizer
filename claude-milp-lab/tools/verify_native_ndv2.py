"""Freeze the training winner before independent native SCIP validation, holdout and a longer-budget audit."""
import argparse
import json
import math
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from milp_lab.runner import run_instance
from milp_lab.storage import fingerprint
from milp_lab.evaluation import compare
from milp_lab.exporter import export_bundle

def read(p): return json.loads(p.read_text())
def record(p,value):
    with p.open("x",encoding="utf-8") as f: json.dump(value,f,indent=2,allow_nan=False)
def summary(r):
    return {**{k:v for k,v in r.items() if k not in ("solution","mapped_solution")},
            "mapped_variables":len(r.get("mapped_solution",{}))}
def ok(r):
    return r["status"]=="optimal" and r["feasible"] and r["verification_errors"]==[] and not r.get("error") and r["gap"]==0

def main(work,release,long_limit):
    ref=ROOT/"examples/teccl_allgather_ndv2"
    inputs=read(ref/"instances.v1.json")
    base=read(work/"baseline-train.json")
    names={"bridge-train.json":"compact-bridge","compact-train.json":"compact"}
    qualified=[]
    quality={"min_speedup":1.05,"max_slowdown":2,"gap_limit":0,"time_limit":base["time_limit"]}
    for name,folder in names.items():
        rows=read(work/name)
        assert rows["reference"]==base["reference"]==fingerprint(ref)
        assert rows["candidate"]==fingerprint(work/"candidates"/folder)
        assert rows["time_limit"]==base["time_limit"] and rows["seed"]==base["seed"]
        assert [x["params_sha256"] for x in rows["rows"]]==[x["params_sha256"] for x in base["rows"]]
        if all(ok(x) for x in rows["rows"]) and compare(base["rows"],rows["rows"],quality)["eligible"]:
            qualified.append((sum(x["process_wall_time"] for x in rows["rows"]),folder))
    if not qualified: raise SystemExit("No eligible training candidate")
    winner=min(qualified)[1]
    cand=work/"candidates"/winner
    selection={"selected":winner,"split_used":"train","source_hashes":fingerprint(cand),"reference_hashes":fingerprint(ref)}
    record(work/"selection.json",selection)
    def pair(case,split,budget,order):
        assert fingerprint(cand)==selection["source_hashes"] and fingerprint(ref)==selection["reference_hashes"]
        pair={"instance":case["id"],"split":split,"scip_limit":budget,"seed":0,"gap_target":0}
        for key in order:
            r=run_instance(ref if key=="reference" else cand,ref,case["params"],seed=0,
                           time_limit=budget,gap_limit=0,timeout_seconds=budget+90)
            r.update(instance_id=case["id"],seed=0)
            pair[key]=summary(r)
            print(split,case["id"],key,r["status"],r.get("objective"),r.get("gap"),r.get("process_wall_time"),flush=True)
        b,c=pair["reference"],pair["candidate"]
        pair["observed_same_quality_speedup"]=(b["process_wall_time"]/c["process_wall_time"] if ok(b) and ok(c) and
                math.isclose(b["objective"],c["objective"],abs_tol=1e-6,rel_tol=1e-8) else None)
        pair["time_to_proof_ratio_lower_bound"]=(budget/c["process_wall_time"] if b["status"]=="timelimit" and ok(c) else None)
        return pair
    for split in ["validation","test"]:
        data=[]
        for idx,case in enumerate(inputs[split]):
            data.append(pair(case,split,30,("candidate","reference") if idx==0 else ("reference","candidate")))
        gate=compare([x["reference"] for x in data],[x["candidate"] for x in data],quality)
        passed=gate["eligible"] and all(ok(x["candidate"]) for x in data)
        record(work/(split+".json"),{"selection_sha256":selection["source_hashes"],"pairs":data,"passed":passed,
            "gate":gate,"gate_note":"Report paired optimal timings separately from time-limited reference evidence."})
        if not passed: raise SystemExit("Did not pass "+split+"; original remains available")
    neg=read(ref/"regression_infeasible.json")["instance"]
    reg=pair(neg,"correctness_only",30,("reference","candidate"))
    record(work/"negative-regression.json",reg)
    if not all(reg[k]["status"]=="infeasible" and not reg[k].get("error") for k in ("reference","candidate")):
        raise SystemExit("Negative regression not confirmed, no release")
    export_bundle(cand,ref,release,{"name":"NDv2 AllGather compact with cross-chassis bridge constraints",
        "type":"native SCIP, empirical on fixed-horizon two-chassis test split","evidence":"runs/ndv2-native-scip-v1",
        "config":{"gap_limit":0,"seeds":[0]},"reference_hashes":selection["reference_hashes"],"candidate_hashes":selection["source_hashes"]})
    if long_limit:
        result=pair(inputs["train"][0],"extended_train_audit",long_limit,("candidate","reference"))
        record(work/"extended-audit.json",result)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("work",type=Path);p.add_argument("release",type=Path)
    p.add_argument("--long-limit",type=int,default=0)
    a=p.parse_args()
    main(a.work.resolve(),a.release.resolve(),a.long_limit)
