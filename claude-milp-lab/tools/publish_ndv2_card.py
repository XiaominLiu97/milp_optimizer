"""Generate the small Studio static summary from the frozen NDv2 release evidence."""
import argparse
import hashlib
import json
import math
from pathlib import Path

BUNDLE = "releases/teccl-ndv2-v1/optimized"
RUN = "runs/ndv2-native-scip-v1"
FILES = {"model.py", "mapping.py", "domain.json", "settings.json"}

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def check(value, why):
    if not value:
        raise ValueError(why)

def finite(value):
    return type(value) in (int, float) and math.isfinite(value)

def optimal(row):
    return (row.get("status")=="optimal" and row.get("feasible") is True and not row.get("error")
            and row.get("verification_errors")==[] and row.get("gap")==0 and finite(row.get("objective"))
            and finite(row.get("original_objective")) and math.isclose(row["original_objective"],row["objective"],abs_tol=1e-6))

def summary_row(pair, split):
    b,c=pair["reference"],pair["candidate"]
    i,seed=pair["instance"],pair["seed"]
    check(pair["split"]==split and type(i) is str and i.startswith("ndv2-") and len(i)<=80, "Unexpected instance or split")
    check(seed==0 and pair["gap_target"]==0 and finite(pair["scip_limit"]) and pair["scip_limit"]>0, "Different quality target")
    for x in (b,c):
        check((x["instance_id"],x["seed"])==(i,seed) and finite(x.get("process_wall_time")) and x["process_wall_time"]>0,"Unpaired measurement or invalid duration")
    check(optimal(c) and c.get("mapped_variables",0)>0, "Candidate did not return a verified optimum")
    check(b.get("status") in {"optimal","timelimit"} and not b.get("error") and b.get("verification_errors")==[], "Invalid reference run")
    if b["status"]=="optimal":
        check(optimal(b) and math.isclose(b["objective"],c["objective"],abs_tol=1e-6), "Reference optimum did not match")
    # Never expose the penalized selection gate or a timeout ratio as an observed speedup.
    return {"instance":i,"candidate_seconds":c["process_wall_time"],"reference_optimal":optimal(b),
            "reference_status":b["status"],"limit_seconds":pair["scip_limit"],
            "same_quality_speedup":b["process_wall_time"]/c["process_wall_time"] if optimal(b) else None}

def generate(root):
    run,bundle=root/RUN,root/BUNDLE
    selection,manifest=read(run/"selection.json"),read(bundle/"manifest.json")
    meta=manifest["metadata"]
    check(not manifest.get("specialization_module") and selection["split_used"]=="train" and meta["evidence"]==RUN,"Not the frozen native SCIP release")
    for side,key,sel in [("candidate","candidate_hashes","source_hashes"),("reference","reference_hashes","reference_hashes")]:
        hashes=meta[key]
        check(set(hashes)==FILES and hashes==selection[sel],"Release fingerprints differ from selected model")
        for name,digest in hashes.items():
            f=bundle/side/name
            check(hashlib.sha256(f.read_text(encoding="utf8").encode()).hexdigest()==digest,"Model differs from the frozen candidate")
            check(hashlib.sha256(f.read_bytes()).hexdigest()==manifest["sha256"][side+"/"+name],"Damaged bundle")
    splits=read(root/"examples/teccl_allgather_ndv2/instances.v1.json")
    for split in ["validation","test"]:
        report=read(run/(split+".json"))
        check(report["passed"] is True and report["selection_sha256"]==selection["source_hashes"],"Unverified split")
        check(len(report["pairs"])==2 and [p["instance"] for p in report["pairs"]]==[r["id"] for r in splits[split]],"Unexpected split instances")
        rows=[summary_row(p,split) for p in report["pairs"]]
    result={"version":1,"bundle":BUNDLE,"test":rows}
    if (run/"extended-audit.json").is_file():
        p=read(run/"extended-audit.json")
        check(p["instance"] in {r["id"] for r in splits["train"]},"Unexpected extended audit instance")
        result["extended_train_audit"]=summary_row(p,"extended_train_audit")
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project-root",type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    output=args.output or args.project_root/"milp_lab/web/ndv2-release.json"
    data=generate(args.project_root)
    pending=output.with_suffix(".json.tmp")
    pending.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    pending.replace(output)
    print(output)
