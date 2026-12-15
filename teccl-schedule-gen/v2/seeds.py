"""Noise sensitivity on frozen weights. No best-of-N selection."""
import argparse
import json
from pathlib import Path
from statistics import mean

import torch

from .infer import run, load
from simulator import Network, replay


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=Path("v2/outputs_full"))
    p.add_argument("--seeds", type=int, nargs="+", default=[42,43,44,45,46])
    args = p.parse_args()
    torch.set_num_threads(1)
    model = load(args.out / "selected.pt")
    rows = [json.loads(s) for s in (args.out / "cases.jsonl").read_text().splitlines()]
    if len(rows) != json.loads((args.out / "comparison.json").read_text())["results"]["all"]["raw"]["n"]:
        raise ValueError("Incomplete results")
    report = {}
    for mode in ("raw", "resample"):
        history = []
        for seed in args.seeds:
            scores = []
            for row in rows:
                result = run(model, row["spec"], seed, mode)
                if result["feasible"]:
                    replay(Network(row["spec"]), result["schedule"])
                scores.append(result["slots"])
            ok = sum(v is not None for v in scores)
            optimal = sum(v == row["opt"] for v, row in zip(scores, rows))
            print(mode, seed, ok, optimal, flush=True)
            history.append(dict(seed=seed, feasible=ok, optimal=optimal, slots=scores))
        report[mode] = dict(feasible_rate=mean(h["feasible"] for h in history)/len(rows),
                            optimal_rate=mean(h["optimal"] for h in history)/len(rows), runs=history)
    (args.out / "seeds.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
