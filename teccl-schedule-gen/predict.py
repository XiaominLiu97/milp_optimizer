"""Run a saved policy on a JSON graph, without loading TE-CCL or SCIP."""
import argparse
import json
from pathlib import Path

from policy import Policy
from simulator import Network, replay, rollout


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, default=Path("example.json"))
    parser.add_argument("--model", type=Path, default=Path("runs/bc.npz"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    net = Network(spec)
    schedule = rollout(net, Policy.load(args.model, args.seed))
    replay(net, schedule)
    result = dict(spec=spec, slots=len(schedule), schedule=schedule, verified=True)
    if "epoch_seconds" in spec:
        result["simulated_seconds"] = len(schedule) * spec["epoch_seconds"]
    if args.out:
        args.out.write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
