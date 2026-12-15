"""Assign complete policy solutions to TE-CCL variables and check original constraints."""
import argparse
import json
from pathlib import Path

from generate import formulation
from simulator import Network, replay


def verify(net, schedule):
    state = replay(net, schedule)
    model = formulation(net, len(schedule), 1)
    model.initialize_variables()
    model.destination_constraints()
    model.node_constraints()
    model.capacity_constraints()
    scip = model.model.scip
    scip.hideOutput()
    sol = scip.createSol()
    # Unset entries in createSol are zero. There is no optimizer repair.
    for t, actions in enumerate(schedule):
        for s, i, j, c in actions:
            scip.setSolVal(sol, model.flow[s][i][j][c][t].expr, 1)
        for s in model.nodes:
            for j in model.nodes:
                for c in model.chunks:
                    arrived = state.eta[j, s * net.chunks + c]
                    if arrived <= t:
                        scip.setSolVal(sol, model.buffer[s][j][c][t].expr, 1)
                    if s != j and arrived <= t + 1:
                        scip.setSolVal(sol, model.total_demand_sat[s][j][c][t].expr, 1)
    if not scip.checkSol(sol, completely=True, original=True):
        raise ValueError("Policy violates TE-CCL")
    scip.freeSol(sol)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, default=Path("runs"))
    args = parser.parse_args()
    counts = {}
    results = json.loads((args.run / "results.json").read_text())
    for split in ("test", "benchmark", "stress"):
        if split not in results:
            continue
        count = 0
        for line in (args.run / f"{split}_schedules.jsonl").read_text().splitlines():
            row = json.loads(line)
            for name in results["epochs"]:
                verify(Network(row["spec"]), row["methods"][name]["schedule"])
                count += 1
        if count != sum(results[split][name]["completed"] for name in results["epochs"]):
            raise ValueError("Missing policy schedules")
        counts[split] = count
        print(split, count, "verified")
    (args.run / "verified.json").write_text(json.dumps(counts, indent=2))


if __name__ == "__main__":
    main()
