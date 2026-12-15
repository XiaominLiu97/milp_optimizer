"""Rebuild the four result indexes from archived runs. Python 3.10+, stdlib only."""
import argparse
import csv
import io
import json
from collections import Counter
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "teccl-schedule-gen"
RUNS = ROOT / "claude-milp-lab/runs"
RESULTS = ROOT / "results"

# Deliberately pin audited runs. A new latest.js must not overwrite old results.
TRIALS = {
    "v2": "joint/20261214-104331-872941",
    "v3": "operators/20261214-105446-b9d279",
    "v3-projection": "operators/20261214-105446-b9d279/projection",
    "v4": "evolution/20261214-111524-43ad8e",
    "v4-deferred": "evolution/20261214-111524-43ad8e/deferred",
    "v5": "hard-backend/20261214-115418-8ed14c",
    "v6": "adaptive/20261214-140351-9154e8",
    "v7": "codesign/20261214-143342-fb52e6",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        if path.suffix == ".csv":
            return list(csv.DictReader(f))
        return [json.loads(line) for line in f if line.strip()]


def check(condition, label):
    if not condition:
        raise ValueError(f"Unexpected archived data in {label}")


def teccl():
    folder = ROOT / "TE-CCL-main/results/exact_perf"
    yield ["seed", "baseline_scip_s", "optimized_scip_s", "baseline_wall_s",
           "optimized_wall_s", "baseline_file", "optimized_file"]
    pairs = []
    for seed, optimized in enumerate(["directmin0", "final1", "final2"]):
        names = [f"baseline{seed}.json", optimized + ".json"]
        a, b = [read(folder / name) for name in names]
        check(a["seed"] == b["seed"] == seed and a["baseline"] and not b["baseline"]
              and not a["error"] and not b["error"] and a["input"] == b["input"], names)
        times = [round(r[key], 6) for key in ("solve_seconds", "wall_seconds") for r in (a, b)]
        pairs.append(times)
        yield [seed, *times, *names]
    yield ["median", *(median(col) for col in zip(*pairs)), "", ""]


def agents():
    yield ["version", "run", "measurements", "optimal", "infeasible", "timelimit", "passed"]
    for version, run in TRIALS.items():
        audit = read(RUNS / run / "audit.json")
        rows = records(RUNS / run / "measurements.jsonl")
        counts = Counter(row["status"] for row in rows)
        total = next(audit[k] for k in ("rows", "experiments", "total", "measurements") if k in audit)
        passed = next(audit[k] for k in ("passed", "eligible", "promote") if k in audit)
        check(len(rows) == total and set(counts) <= {"optimal", "infeasible", "timelimit"}, run)
        for status, field in [("optimal", "optimal"), ("infeasible", "infeasible"),
                              ("timelimit", "timeouts"), ("timelimit", "timeout")]:
            if field in audit:
                check(counts[status] == audit[field], run)
        yield [version, run, total, counts["optimal"], counts["infeasible"], counts["timelimit"], passed]


def index(rows, key):
    result = {key(row): row for row in rows}
    check(len(result) == len(rows), "duplicate instance ID")
    return result


def scheduling():
    yield ["case", "nodes", "chunks", "opt_slots", "v1_bc", "v1_flow", "v2_raw",
           "v2_resample", "v3_matching", "v3_flow", "one_step", "bound_search",
           "value_search", "v3_retest_ms", "value_search_ms", "v3_over_value"]
    v1 = {f"{part}-{i}": row for part in ("test", "benchmark", "stress")
          for i, row in enumerate(records(GEN / f"runs/{part}_schedules.jsonl"), 1)}
    v2, v3 = [index(records(GEN / path / "cases.jsonl"), lambda r: f"{r['split']}-{r['id']}")
              for path in ("v2/outputs_full", "v3/outputs")]
    values = index([r for r in records(GEN / "value/outputs/cases.csv") if r["split"] != "scale"],
                   lambda r: (r["key"], r["method"]))
    check(len(v1) == 96 and v1.keys() == v2.keys() == v3.keys(), "ScheduleGen cases")
    for key, first in v1.items():
        a, b = v2[key], v3[key]
        check(first["graph"] == a["graph"] == b["graph"] and first["expert"] == a["opt"] == b["opt"], key)
        base, one, bound, fast = [values[key, m] for m in ("v3", "one", "bound", "fast")]
        check(int(base["slots"]) == b["flow"]["slots"] and int(fast["opt"]) == b["opt"], key)
        times = float(base["ms"]), float(fast["ms"])
        yield [key, b["spec"]["nodes"], b["spec"]["chunks"], b["opt"],
               *(first["methods"][m]["slots"] for m in ("bc", "flow")),
               *(a[m]["slots"] if a[m]["feasible"] else "" for m in ("raw", "resample")),
               b["matching"]["slots"], b["flow"]["slots"], one["slots"], bound["slots"],
               fast["slots"], *(round(t, 6) for t in times), round(times[0] / times[1], 6)]


def fmip():
    yield ["experiment", "case", "opt_slots", "gen_slots", "fmip_scip_slots", "raw_slots",
           "compact_scip_slots", "gen_ms", "fmip_scip_ms", "fmip_scip_over_gen"]
    for name in ("fmip_teccl", "fmip_paper"):
        root = GEN / name / "outputs"
        data = index(records(root / "cases.csv"), lambda r: (r["id"], r["method"]))
        keys = [key for key, method in data if method == "gen"]
        check(len(keys) == 96, name)
        for key in keys:
            rows = [data[key, method] for method in ("gen", "fmip_ps", "raw", "compact")]
            evidence = read(root / f"verified/{key}.json")
            source = read(GEN / f"value/outputs/main/{key}.json")
            check(evidence["spec"] == source["spec"] and
                  all(int(r["opt"]) == source["opt"] == evidence["opt"] for r in rows), key)
            gen, ps = rows[:2]
            times = float(gen["median_ms"]), float(ps["median_ms"])
            paired = gen["feasible"] == ps["feasible"] == "1"
            yield [name, key, gen["opt"], *(r["slots"] if r["feasible"] == "1" else "" for r in rows),
                   *(round(t, 6) for t in times), round(times[1] / times[0], 6) if paired else ""]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare without overwriting CSVs")
    args = parser.parse_args()
    tables = {"01-teccl/ndv2.csv": teccl, "02-agent-team/trials.csv": agents,
              "03-schedulegen/decisions.csv": scheduling, "04-fmip/comparison.csv": fmip}
    for name, build in tables.items():
        path = RESULTS / name
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(build())
        if args.check:
            check(path.read_text(encoding="utf-8") == buf.getvalue(), name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(buf.getvalue(), encoding="utf-8", newline="")
        print(name)


if __name__ == "__main__":
    main()
