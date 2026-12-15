"""Recheck all schedules and certificates before producing paired statistics."""
import csv
import json
from collections import Counter
from statistics import median,mean
from simulator import Network,replay
from .suite import check,write,SIZES
from .multi import cases,ROOT
from .multi_proof import prove

SHA="3e25195020f86e9b078dfb424275ed76c815e7144271396a6fa845af54dfa69d"


def load(folder,key,spec,opt):
    row=json.loads((ROOT/folder/(key+".json")).read_text())
    if row["status"]=="error" and row.get("exit")==-6:
        diagnostics=(ROOT/folder/(key+".stderr")).read_text()
        if "std::bad_alloc" in diagnostics:
            row["status"]="memory"
    assert row["spec"]==spec and row["lower"]==opt
    assert row["wall"]==(180 if folder=="v3_180" else 60) and row["memory_mib"]==2560
    assert row["method"]==("v3" if folder.startswith("v3") else "milp")
    if row["method"]=="v3":
        assert row["checkpoint"]==SHA and row["seed"]==42 and row["steps"]==4
    else:
        assert row["scip_limit"]==(60 if folder=="milp60" else 3)
    if row["status"]=="ok":
        assert len(row["schedule"])==row["slots"]>=opt
        assert check(spec,row["schedule"])==spec["nodes"]*(spec["nodes"]-1)*spec["chunks"]
        replay(Network(spec),row["schedule"])
    else:
        assert row["status"] in ("timelimit","memory","wall") and not row.get("schedule")
        assert not row.get("slots")
    return row


def records():
    for key,spec in cases():
        opt=prove(key,spec)
        n,c=spec["nodes"],spec["chunks"]
        item=dict(key=key,n=n,chunks=c,name=spec["name"],demands=n*(n-1)*c,opt=opt)
        v=load("v3",key,spec,opt)
        m=load("milp",key,spec,opt)
        ext=load("milp60",key,spec,opt) if m["status"]=="timelimit" else m
        long=load("v3_180",key,spec,opt) if (n*c<=128 or spec["name"]=="ring") and v["status"]=="wall" else None
        for label,r in (("v3",v),("milp3",m),("milp",ext),("v3_180",long)):
            for field in ("status","seconds","slots","peak_rss_mib"):
                item[label+"_"+field]=r.get(field) if r else None
        item.update(v3_progress=v["progress"][0],v3_peak_candidates=v["progress"][1],
                    milp_retested=ext is not m)
        yield item


def summarize(group):
    result=dict(count=len(group))
    for method in ("v3","milp","milp3"):
        success=[x for x in group if x[method+"_status"]=="ok"]
        optimal=sum(x[method+"_slots"]==x["opt"] for x in success)
        ts=[x[method+"_seconds"] for x in success]
        result[method]=dict(status=dict(Counter(x[method+"_status"] for x in group)),
             feasible=len(success),optimal=optimal,median_success_s=median(ts) if ts else None,
             mean_gap=mean(x[method+"_slots"]/x["opt"]-1 for x in success) if ts else None)
    pairs=[x["milp_seconds"]/x["v3_seconds"] for x in group if x["milp_slots"] and x["v3_slots"]]
    result.update(paired=len(pairs),speedup=median(pairs) if pairs else None)
    return result


if __name__=="__main__":
    rows=list(records())
    assert len(set(x["key"] for x in rows))==len(rows)==54
    with (ROOT/"cases.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary={"all":summarize(rows)}
    for n in SIZES:
        summary[str(n)]=summarize([x for x in rows if x["n"]==n])
        for c in (2,4,8):
            group=[x for x in rows if x["n"]==n and x["chunks"]==c]
            assert len(group)==6
            summary[f"{n}x{c}"]=summarize(group)
    write(ROOT/"summary.json",summary)
    print(json.dumps(summary["all"],indent=2))
