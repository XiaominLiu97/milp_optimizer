"""Select checkpoints on validation data only."""
import argparse
import json
import shutil
from collections import Counter
from pathlib import Path

import torch

from .data import read
from .infer import load, run


def validate(model, rows, mode, steps=4):
    stats = Counter()
    gaps = []
    for row in rows:
        result = run(model, row["spec"], 42, mode, steps)
        if result["feasible"]:
            stats["feasible"] += 1
            gap = result["slots"] / len(row["schedule"]) - 1
            if gap == 0:
                stats["optimal"] += 1
            gaps.append(gap)
        else:
            stats[result["failure"]] += 1
        stats["retries"] += result["retries"]
    return dict(stats, mean_gap=sum(gaps)/len(gaps) if gaps else None)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=Path("v2/outputs"))
    p.add_argument("--data", type=Path, default=Path("data"))
    args = p.parse_args()
    torch.set_num_threads(1)
    rows = read(args.data, "val")
    results = {}
    for path in sorted(args.out.glob("epoch*.pt")):
        model = load(path)
        stats = {mode: validate(model, rows, mode) for mode in ("raw", "resample")}
        results[path.name] = stats
        print(path.name, stats, flush=True)

    def score(name):
        r, raw = results[name]["resample"], results[name]["raw"]
        return (r.get("feasible", 0), r.get("optimal", 0), raw.get("optimal", 0),
                raw.get("feasible", 0), -(r["mean_gap"] or 0))

    best = max(results, key=score)
    print("Selected", best)
    shutil.copyfile(args.out / best, args.out / "selected.pt")
    (args.out / "validation.json").write_text(json.dumps(dict(best=best, scores=results), indent=2))


if __name__ == "__main__":
    main()
