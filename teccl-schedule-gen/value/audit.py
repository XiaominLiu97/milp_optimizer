"""Recheck archived schedules and the evidence for each optimal makespan."""
import json
from collections import Counter
from pathlib import Path

from generate import formulation, fingerprint
from simulator import Network, replay
from scale.suite import check, write
from verify import verify

OUT = Path(__file__).resolve().parent / "outputs"


def read(name):
    return [json.loads(line) for line in Path(name + ".jsonl").read_text().splitlines()]


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    train = read("data/train") + read("v2/extra/train")
    val = read("data/val")
    seen = {fingerprint(r["spec"]) for r in train + val}
    assert len(seen) == len(train) + len(val) == 640
    for r in train:
        net = Network(r["spec"])
        check(r["spec"], r["schedule"])
        replay(net, r["schedule"])
        assert not r.get("certificate") and r["makespan_optimal"]
        assert [x["horizon"] for x in r["attempts"]] == list(range(net.lower, len(r["schedule"])+1))
        assert all(x["status"] == "infeasible" for x in r["attempts"][:-1])
        assert r["attempts"][-1]["status"] in ("optimal", "timelimit")
    stats = dict(training_rows=len(train), paper_optimal=sum(r["paper_optimal"] for r in train),
                 final_status=Counter(r["attempts"][-1]["status"] for r in train))
    cases = []
    for name in ("data/test", "data/benchmark", "stress32/stress"):
        rows = read(name)
        ids = {fingerprint(r["spec"]) for r in rows}
        assert seen.isdisjoint(ids)
        seen.update(ids)
        for i, r in enumerate(rows,1):
            key = name.split("/")[-1] + "-" + str(i)
            record = json.loads((OUT/"main"/(key+".json")).read_text())
            spec = record["spec"]
            assert spec == r["spec"]
            net = Network(spec)
            result = record["results"]
            plan = result["fast"]["schedule"]
            check(spec, plan)
            verify(net, plan)  # includes replay, then SCIP checkSol, without optimization
            assert len(plan) == record["opt"] == len(r["schedule"]) >= net.lower
            excluded = []
            for h in range(net.lower, len(plan)):
                model = formulation(net, h, 10., feasibility=True)
                model.encode_problem()
                status = str(model.model.scip.getStatus())
                if status != "infeasible":
                    raise RuntimeError((key,h,status))
                excluded.append(h)
            direct = result["milp"]
            if direct["schedule"]:
                check(spec, direct["schedule"])
                assert len(direct["schedule"]) == len(plan)
            else:
                assert direct["meta"]["status"] == "timelimit"
            cases.append(dict(key=key,lower=net.lower,slots=len(plan),scip_checked=True,
                              infeasible_horizons=excluded,reference_witness=r.get("certificate","SCIP"),
                              timed_milp_slots=direct["slots"]))
    assert len(cases)==96
    stats.update(checked=len(cases),at_lower=sum(not c["infeasible_horizons"] for c in cases),
                 timed_out=sum(c["timed_milp_slots"] is None for c in cases))
    write(OUT/"audit.json",dict(summary=stats,cases=cases))
    print(stats)


if __name__ == "__main__":
    main()
