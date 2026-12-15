"""Project two independently archived upstream SCIP schedules into the frozen NDv2 candidate."""
import json
import math
from pathlib import Path
import sys

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from milp_lab.worker import build_model,load_module,verify_solution

def audit(source,candidate,archive):
    from pyscipopt import Model
    comparisons=json.loads((archive/"comparison.json").read_text())
    report=[]
    for idx in [0,1]:
        spec=comparisons["models"][idx]
        params=json.loads((source/"params.json").read_text())
        params["InstanceParams"]["num_epochs"]=spec["horizon"]
        params["use_one_less_epoch"]=spec["one_less_epoch_constraint"]
        # The upstream outer scheduler changed the physical epoch duration
        # between subproblems. Reconstruct it from the archived native CIP,
        # not from a new experiment's slowest-link default. This intra-chassis
        # link holds at least one chunk per epoch on both archived inputs.
        cip=Model();cip.hideOutput();cip.readProblem(str(archive/f"model_{idx:03d}.cip"))
        old_rows={c.name:c for c in cip.getConss()}
        cap=load_module(source/"model.py").describe(params)["capacity"][0][2]
        width=cip.getRhs(old_rows["capacity_i_0_j_2_k_1"])
        assert width>=1
        duration=width/cap
        params["InstanceParams"].update(epoch_type=3,epoch_duration=duration)
        table={}
        with (archive/f"model_{idx:03d}.sol").open() as f:
            for line in f:
                ls=line.split()
                if not ls: continue
                if ls[:2]==["objective","value:"]: objective=float(ls[2]); continue
                table[ls[0]]=float(ls[1])
        original,compact=build_model(source,params),build_model(candidate,params)
        try:
            names={v.name for v in original.getVars(transformed=False)}
            cnames={v.name for v in compact.getVars(transformed=False)}
            assert set(old_rows)=={c.name for c in original.getConss()}
            assert names=={v.name for v in cip.getVars(transformed=False)}
            for c in original.getConss():
                old=old_rows[c.name]
                assert c.getConshdlrName()==old.getConshdlrName()=="linear"
                assert original.getValsLinear(c)==cip.getValsLinear(old)
                assert all(math.isclose(getattr(original,method)(c),getattr(cip,method)(old),abs_tol=1e-6,rel_tol=1e-7)
                           for method in ("getRhs","getLhs"))
            assert set(table)<=names and cnames<=names
            values={name:table.get(name,0.) for name in names}
            projected={name:values[name] for name in cnames}
        finally: original.freeProb();compact.freeProb();cip.freeProb()
        reconstructed=load_module(candidate/"mapping.py").map_solution(params,projected)
        orig=verify_solution(source,params,values,objective,"minimize")
        cand=verify_solution(candidate,params,projected,objective,"minimize")
        restored=verify_solution(source,params,reconstructed,objective,"minimize")
        maxdiff=max(abs(v-reconstructed[k]) for k,v in values.items())
        if not all(x[0] for x in (orig,cand,restored)) or maxdiff>1e-6:
            raise ValueError((spec["file"],orig,cand,restored,maxdiff,
                 [(k,v,reconstructed[k]) for k,v in values.items() if abs(v-reconstructed[k])>1e-6][:8]))
        report.append({"archived_model":spec["file"],"horizon":spec["horizon"],"epoch_duration":duration,"archived_rows_match_reference":True,"objective":objective,
            "upstream_checked":orig[0],"candidate_checked":cand[0],"restored_original_checked":restored[0],
            "max_original_variable_roundtrip_error":maxdiff})
    return report

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("candidate",type=Path);p.add_argument("archive",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args()
    result=audit(root/"examples/teccl_allgather_ndv2",a.candidate,a.archive)
    with a.output.open("x") as f: json.dump(result,f,indent=2)
    print(json.dumps(result))
