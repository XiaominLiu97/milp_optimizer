"""Paired full-schedule CPU benchmark. Each method starts from the same spec."""
import argparse
import hashlib
import json
import logging
import time
from pathlib import Path
from statistics import median

import numpy as np
import scipy
import torch

from compare_direct import direct
from simulator import Network, replay
from verify import verify
from v2.benchmark import stats
from v2.data import read
from v2.infer import load
from .infer import WEIGHTS, run


def measure(model, spec, seed, repeats):
    timings = []
    for k in range(repeats):
        start = time.perf_counter()
        new = run(model, spec, seed)
        timings.append(1000 * (time.perf_counter() - start))
        if k and new != plan:
            raise ValueError("Changed schedule under identical noise")
        plan = new
    return dict(ms=median(timings), timings=timings, schedule=plan, slots=len(plan),
                feasible=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=Path("v3/outputs"))
    p.add_argument("--seconds", type=float, default=3.)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()
    if args.seconds <= 0 or args.repeats < 1:
        p.error("Expected positive timeout and repetitions")
    logging.getLogger().setLevel(logging.ERROR)
    torch.set_num_threads(1)
    model = load(WEIGHTS)
    datasets = {s: read("stress32" if s == "stress" else "data", s)
                for s in ("val", "test", "benchmark", "stress")}
    seen = {r["graph"] for folder in ("data","v2/extra") for r in read(folder, "train")}
    for rows in datasets.values():
        keys = {r["graph"] for r in rows}
        if seen & keys:
            raise ValueError("Cross-split graph leakage")
        seen |= keys
    warmup = datasets["val"][0]["spec"]
    direct(warmup, args.seconds)
    run(model, warmup, args.seed)
    args.out.mkdir(parents=True, exist_ok=False)
    settings = dict(**vars(args), steps=4, torch=str(torch.__version__), scipy=scipy.__version__,
                    numpy=np.__version__, weights_sha256=hashlib.sha256(WEIGHTS.read_bytes()).hexdigest())
    methods = ("milp", "flow", "matching")
    groups = {}
    with (args.out / "cases.jsonl").open("w") as output:
        for split in ("test", "benchmark", "stress"):
            groups[split] = []
            for number, ref in enumerate(datasets[split], 1):
                spec = ref["spec"]
                row = dict(split=split, id=number, spec=spec, graph=ref["graph"], opt=len(ref["schedule"]))
                start = time.perf_counter()
                plan, status = direct(spec, args.seconds)
                ms = (time.perf_counter() - start) * 1000
                row["milp"] = dict(ms=ms, feasible=bool(plan), slots=len(plan) if plan else None,
                                   status=status, schedule=plan)
                row["flow"] = measure(model, spec, args.seed, args.repeats)
                row["matching"] = measure(None, spec, args.seed, args.repeats)
                net = Network(spec)
                for name in methods:
                    result = row[name]
                    if not result["feasible"]:
                        if name != "milp" or status != "timelimit":
                            raise ValueError("Unexpected failure")
                        continue
                    replay(net, result["schedule"])
                    if result["slots"] < row["opt"] or (name == "milp" and result["slots"] != row["opt"]):
                        raise RuntimeError("Reference disagrees with measured schedule")
                    if name != "milp":
                        verify(net, result["schedule"])
                        result["scip_checked"] = True
                groups[split].append(row)
                print(json.dumps(row), file=output, flush=True)
                if number % 10 == 0 or number == len(datasets[split]):
                    print(split, number, "flow_opt", sum(r["flow"]["slots"]==r["opt"] for r in groups[split]), flush=True)
    groups["all"] = [r for subset in groups.values() for r in subset]
    summary = {}
    for split, rows in groups.items():
        summary[split] = {m: stats(rows,m) for m in methods}
        diffs = [r["flow"]["slots"] - r["matching"]["slots"] for r in rows]
        summary[split]["flow_vs_matching"] = dict(wins=sum(d<0 for d in diffs),
            ties=diffs.count(0), losses=sum(d>0 for d in diffs))
    print(summary["all"])
    (args.out / "comparison.json").write_text(json.dumps(
        dict(settings=settings, results=summary), default=str, indent=2))


if __name__ == "__main__":
    main()
