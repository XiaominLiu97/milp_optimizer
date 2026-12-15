"""Closed-loop test evaluation. No expert actions are supplied to any policy."""
import argparse
import json
import time
from pathlib import Path

import numpy as np

from policy import Policy, read_split
from simulator import Network, replay, rollout


def scarcity(state, actions):
    """Prefer deliveries with few senders, then fast links and rare pieces."""
    s, i, j, c = actions.T
    piece = s * state.net.chunks + c
    keys = j * state.eta.shape[1] + piece
    count = np.bincount(keys)[keys]
    copies = np.isfinite(state.eta[:, piece]).sum(0)
    return -count * 100 - state.net.delay[i, j] * 10 - copies


def evaluate(row, rank):
    net = Network(row["spec"])
    expert = len(row["schedule"])
    start = time.perf_counter()
    schedule = rollout(net, rank)
    elapsed = time.perf_counter() - start
    replay(net, schedule)
    if len(schedule) < expert:
        raise ValueError("Policy beat a certified optimum. Check simulator!")
    return dict(slots=len(schedule), gap=len(schedule) / expert - 1,
                rollout_ms=elapsed * 1000, schedule=schedule)


def summarize(results, name):
    scores = [row["methods"][name] for row in results]
    gaps = np.asarray([s["gap"] for s in scores])
    return dict(completed=len(scores), optimal=int((gaps == 0).sum()),
                mean_slots=float(np.mean([s["slots"] for s in scores])),
                mean_gap=float(gaps.mean()), worst_gap=float(gaps.max()),
                median_ms=float(np.median([s["rollout_ms"] for s in scores])),
                vs_greedy=[sum(int(np.sign(s["slots"] - r["methods"]["greedy"]["slots"])) == k
                               for s, r in zip(scores, results)) for k in (-1, 0, 1)])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--run", type=Path, default=Path("runs"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--stress", type=Path)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    config = json.loads((args.run / "config.json").read_text())
    kinds = ["bc", "flow"] if config["kind"] == "both" else [config["kind"]]
    report = {"seed": args.seed, "repeats": args.repeats, "epochs": {}}
    for kind in kinds:
        with np.load(args.run / f"{kind}.npz") as weights:
            report["epochs"][kind] = int(weights["epoch"])
    print(report)
    seen = set()
    splits = ["train", "val", "test", "benchmark"]
    if args.stress:
        splits.append("stress")
    for split in splits:
        rows = read_split(args.stress if split == "stress" else args.data, split)
        keys = {row["graph"] for row in rows}
        if keys & seen:
            raise ValueError("Cross-split topology leakage")
        seen.update(keys)
        if split in ("train", "val"):
            continue
        methods = {"greedy": None, "scarcity": scarcity}
        methods.update({kind: Policy.load(args.run / f"{kind}.npz", args.seed) for kind in kinds})
        results = []
        for row in rows:
            spec = row["spec"]
            replay(Network(spec), row["schedule"])
            scores = {name: evaluate(row, fn) for name, fn in methods.items()}
            results.append(dict(graph=row["graph"], spec=spec, expert=len(row["schedule"]), methods=scores))
            if split == "benchmark":
                print(spec["name"], spec["chunks"], results[-1]["expert"],
                      {name: s["slots"] for name, s in scores.items()})
        summary = {name: summarize(results, name) for name in methods}
        summary["expert"] = dict(mean_slots=float(np.mean([r["expert"] for r in results])),
                                 median_ms=float(np.median([r["expert_seconds"] for r in rows])) * 1000)
        if "flow" in kinds:
            gaps = [summary["flow"]["mean_gap"]]
            for seed in range(args.seed + 1, args.seed + args.repeats):
                policy = Policy.load(args.run / "flow.npz", seed)
                gaps.append(float(np.mean([evaluate(row, policy)["gap"] for row in rows])))
            summary["flow"]["seed_gaps"] = gaps
        print(split, json.dumps(summary, indent=2))
        report[split] = summary
        with (args.run / f"{split}_schedules.jsonl").open("w") as out:
            for result in results:
                print(json.dumps(result), file=out)
    (args.run / "results.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
