"""Paired comparison of two exported SCIP bundles, with no schedule constructor or cache."""
import argparse
import json
import statistics
from pathlib import Path
from benchmark_teccl_speed import ROOT, load, qualified, timed

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ["old","candidate","output"]:
        p.add_argument("--"+name,required=True,type=Path)
    p.add_argument("--export-from",type=Path,help="Export this candidate into a new --candidate directory before benchmarking")
    a=p.parse_args()
    if a.export_from:
        from milp_lab.exporter import export_bundle
        export_bundle(a.export_from,ROOT/"examples/teccl_allgather",a.candidate,
                      {"name":"experimental compact Mesh MILP, SCIP only","config":{"gap_limit":0,"seeds":[0]}})
    solvers=[load(a.old.resolve(),"archived_scip"),load(a.candidate.resolve(),"compact_scip")]
    data=[]
    for idx,(chunks,epochs) in enumerate(((1,7),(2,8),(3,6),(4,7))):
        params=json.loads((ROOT/"examples/teccl_allgather/params.json").read_text())
        params["InstanceParams"].update(num_chunks=chunks,num_epochs=epochs)
        rows=[]
        for rep in range(3):
            group={}
            for i in ((0,1) if (idx+rep)%2==0 else (1,0)):
                r,ms=timed(solvers[i].solve,params,time_limit=20)
                group[("old","compact")[i]]={"ms":ms,"scip_ms":r["solve_time"]*1000,"status":r["status"],
                    "verified_optimal":qualified(r),"objective":r["objective"],"variables":r["n_vars"],"constraints":r["n_cons"]}
            rows.append(group)
        ok=all(g["old"]["verified_optimal"] and g["compact"]["verified_optimal"] and
               g["old"]["objective"]==g["compact"]["objective"] for g in rows)
        meds={k:{v:statistics.median(g[k][v] for g in rows) for v in ("ms","scip_ms")} for k in ("old","compact")}
        ratio=lambda v: meds["old"][v]/meds["compact"][v] if ok else None
        data.append({"chunks":chunks,"epochs":epochs,"checked":ok,"medians":meds,
                     "end_to_end_speedup":ratio("ms"),"scip_speedup":ratio("scip_ms"),"runs":rows})
        print(chunks,epochs,ok,ratio("ms"),ratio("scip_ms"),flush=True)
    a.output.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n")
    if not all(c["checked"] for c in data): raise SystemExit(1)
