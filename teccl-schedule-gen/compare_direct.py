"""Compare time to construct complete schedules, with no secondary PAPER objective."""
import argparse
import json
import time
from pathlib import Path
from statistics import median

from generate import formulation
from policy import Policy, read_split
from simulator import Network, replay, rollout


def direct(spec, seconds):
    net = Network(spec)
    # No access to the reference answer. Try horizons in ascending order.
    for h in range(net.lower, net.volume * net.n * int(net.delay.max()) + 1):
        model = formulation(net, h, seconds, feasibility=True)
        model.encode_problem()
        scip = model.model.scip
        if str(scip.getStatus()) == "infeasible":
            continue
        if scip.getBestSol() is None:
            return None, str(scip.getStatus())
        schedule = [[] for _ in range(h)]
        for v in model.model.getVars():
            if v.varName.startswith("flow_") and v.x > .5:
                s, i, j, c, t = map(int, v.varName.split("_")[1:])
                schedule[t].append([s, i, j, c])
        return schedule, str(scip.getStatus())
    raise RuntimeError("No feasible horizon")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--run", type=Path, default=Path("runs"))
    parser.add_argument("--stress", type=Path, default=Path("stress32"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args()
    summary = {}
    for split in ("test", "benchmark", "stress"):
        rows = read_split(args.stress if split == "stress" else args.data, split)
        models = {k: Policy.load(args.run / f"{k}.npz", 42) for k in ("bc", "flow")}
        results = []
        saved = (args.run / f"{split}_schedules.jsonl").read_text().splitlines()
        for idx, row in enumerate(rows):
            spec = row["spec"]
            result = {"id": idx + 1, "graph": row["graph"], "optimal_slots": len(row["schedule"])}
            for k, policy in models.items():
                times = []
                for repeat in range(5):
                    # Reuse the exact same noise stream for repeated timing measurements.
                    if repeat == 0:
                        initial = policy.rng.bit_generator.state
                    policy.rng.bit_generator.state = initial
                    start = time.perf_counter()
                    schedule = rollout(Network(spec), policy)
                    times.append((time.perf_counter() - start) * 1000)
                replay(Network(spec), schedule)
                assert schedule == json.loads(saved[idx])["methods"][k]["schedule"]
                result[k] = dict(ms=median(times), slots=len(schedule))
            start = time.perf_counter()
            path, status = direct(spec, args.seconds)
            elapsed = 1000 * (time.perf_counter() - start)
            if path is not None:
                replay(Network(spec), path)
                assert len(path) == result["optimal_slots"]
            result["milp"] = dict(status=status, ms=elapsed, slots=len(path) if path else None)
            results.append(result)
            if split == "stress":
                print(idx + 1, status, round(elapsed, 1), flush=True)
        matched = [r for r in results if r["milp"]["slots"] is not None]
        means = {k: median(r[k]["ms"] for r in matched) for k in ("milp", "bc", "flow")}
        report = dict(n=len(rows), matched=len(matched), matched_median_ms=means,
                      matched_optimal={k: sum(r[k]["slots"] == r["optimal_slots"] for r in matched)
                                       for k in models},
                      all_median_ms={k: median(r[k]["ms"] for r in results) for k in models},
                      paired_median_speedup={k: median(r["milp"]["ms"] / r[k]["ms"] for r in matched)
                                             for k in models})
        print(split, report, flush=True)
        summary[split] = {**report, "results": results}
    (args.run / "direct_comparison.json").write_text(json.dumps(
        dict(seconds_per_horizon=args.seconds, seed=42, splits=summary), indent=2))


if __name__ == "__main__":
    main()
