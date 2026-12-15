"""Generate additional training-only examples without overlapping any evaluation graph."""
import argparse
import json
import logging
import random
from pathlib import Path

from generate import solve, synthetic, fingerprint
from .data import read


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--count", type=int, default=400)
    p.add_argument("--seed", type=int, default=20261214)
    p.add_argument("--out", type=Path, default=Path("v2/extra"))
    args = p.parse_args()
    logging.getLogger().setLevel(logging.ERROR)
    rng = random.Random(args.seed)
    seen = {r["graph"] for split in ("train", "val", "test", "benchmark", "stress")
            for r in read("stress32" if split == "stress" else "data", split)}
    args.out.mkdir(parents=True, exist_ok=False)
    count = 0
    with (args.out / "train.jsonl").open("w") as out, (args.out / "rejected.jsonl").open("w") as bad:
        while count < args.count:
            spec = synthetic(rng, [4, 5, 6, 6, 7])
            if rng.random() < .5:
                for link in spec["links"]:
                    if rng.random() < .3:
                        link[2] = 3 - link[2]
                    if rng.random() < .18:
                        link[3] = 3 - link[3]
            spec["chunks"] = rng.choice([1, 2, 2, 3] if spec["nodes"] <= 6 else [1, 2])
            key = fingerprint(spec)
            if key in seen:
                continue
            seen.add(key)
            row = solve(spec, .7)
            row.update(graph=key, split="train")
            if "rejected" in row:
                print(json.dumps(row), file=bad)
                continue
            print(json.dumps(row), file=out, flush=True)
            count += 1
            if count % 50 == 0:
                print(count, flush=True)
    (args.out / "COMPLETE").touch()


if __name__ == "__main__":
    main()
