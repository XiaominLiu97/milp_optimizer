"""Audit all intermediate actions under several independent inference seeds."""
import argparse
import json
from pathlib import Path
from statistics import mean

import torch
from simulator import State, Network, replay
from v2.infer import load
from .infer import WEIGHTS, run


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=Path("v3/outputs"))
    p.add_argument("--seeds", type=int, nargs="+", default=[42,43,44,45,46])
    args = p.parse_args()
    torch.set_num_threads(1)
    model = load(WEIGHTS)
    config = json.loads((args.out / "comparison.json").read_text())
    rows = [json.loads(line) for line in (args.out / "cases.jsonl").read_text().splitlines()]
    if len(rows) != config["results"]["all"]["flow"]["n"]:
        raise ValueError("Incomplete data")
    records = []
    for seed in args.seeds:
        count = 0
        def inspect(state, group):
            nonlocal count
            scratch = State(state.net)
            scratch.t, scratch.eta = state.t, state.eta.copy()
            scratch.step(group)
            count += 1

        slots = []
        for row in rows:
            spec = row["spec"]
            plan = run(model, spec, seed, audit=inspect)
            if seed == config["settings"]["seed"] and plan != row["flow"]["schedule"]:
                raise RuntimeError("Benchmark not reproducible")
            replay(Network(spec),plan)
            if len(plan) < row["opt"]:
                raise RuntimeError("Incorrect lower bound or simulation")
            slots.append(len(plan))
        gaps = [value/row["opt"]-1 for row,value in zip(rows, slots)]
        item = dict(seed=seed, feasible=len(rows), optimal=gaps.count(0), gap=mean(gaps),
                    checked_endpoints=count)
        print(item,flush=True)
        records.append(dict(item,slots=slots))
    (args.out / "seeds.json").write_text(json.dumps(
        dict(runs=records, optimal_rate=mean(r["optimal"] for r in records)/len(rows),
             mean_gap=mean(r["gap"] for r in records)),indent=2))


if __name__ == "__main__":
    main()
