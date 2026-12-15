"""Separate, fixed out-of-distribution suite. No model training or selection."""
import argparse
import json
import random
import time
from pathlib import Path

from generate import fingerprint, solve
from simulator import Network, rollout
from verify import verify
from evaluate import scarcity


def certify(row):
    """A verified feasible point at the independent lower bound proves optimality."""
    net = Network(row["spec"])
    start = time.perf_counter()
    schedule = rollout(net)
    witness = "greedy"
    if len(schedule) > net.lower:
        schedule = rollout(net, scarcity)
        witness = "scarcity"
    if len(schedule) > net.lower:
        rng = random.Random(17)
        for _ in range(100):
            schedule = rollout(net, lambda s, a: scarcity(s, a) + [rng.random() for _ in a])
            if len(schedule) == net.lower:
                witness = "random_ties"
                break
    if len(schedule) == net.lower:
        verify(net, schedule)
        elapsed = sum(a["seconds"] for a in row["attempts"] + row.get("paper_attempts", []))
        del row["rejected"]
        row.update(schedule=schedule, lower=net.lower, makespan_optimal=True,
                   paper_optimal=False, certificate=witness + "_at_lower_bound",
                   expert_seconds=elapsed + time.perf_counter() - start)


def directed(rng, index):
    n = 8 + index % 2
    edges = {(i, (i + offset) % n) for i in range(n) for offset in (-1, 1)}
    p = rng.uniform(.2, .45)
    edges.update((i, j) for i in range(n) for j in range(n) if i != j and rng.random() < p)
    links = [[i, j, 1 + int(rng.random() < .35), 1 + int(rng.random() < .3)]
             for i, j in sorted(edges)]
    return dict(name="Directed", nodes=n, chunks=2 + index // 2 % 2,
                links=links, epoch_seconds=.000625)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("stress_data"))
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--count", type=int, default=32)
    parser.add_argument("--seconds", type=float, default=2)
    parser.add_argument("--reuse", type=Path, help="Reuse solved graphs from a previous stress run")
    args = parser.parse_args()
    if args.count < 1 or args.seconds <= 0:
        parser.error("Expected positive count and seconds")
    rng = random.Random(args.seed)
    cached = {}
    if args.reuse:
        for file in ("stress.jsonl", "rejected.jsonl"):
            for line in (args.reuse / file).read_text().splitlines():
                row = json.loads(line)
                if "rejected" in row:
                    certify(row)
                if "rejected" not in row:
                    cached[row["graph"]] = row
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "config.json").write_text(json.dumps(vars(args), default=str, indent=2))
    seen = set()
    with (args.out / "stress.jsonl").open("w") as output, (args.out / "rejected.jsonl").open("w") as fail:
        for index in range(args.count):
            spec = directed(rng, index)
            key = fingerprint(spec)
            if key in seen:
                raise ValueError("Duplicate graph")
            seen.add(key)
            row = cached.get(key)
            if row is None or row["spec"] != spec:
                row = solve(spec, args.seconds)
                if "rejected" in row:
                    first = row["attempts"]
                    row = solve(spec, max(10, args.seconds), feasibility=True)
                    row["paper_attempts"] = first
                    row["retry"] = "feasibility"
                    if "expert_seconds" in row:
                        row["expert_seconds"] += sum(a["seconds"] for a in first)
                    else:
                        certify(row)
            row.update(split="stress", graph=key)
            print(json.dumps(row), file=fail if "rejected" in row else output, flush=True)
            print(index + 1, row["attempts"][-1], row.get("rejected", "ok"))
    (args.out / "COMPLETE").touch()


if __name__ == "__main__":
    main()
