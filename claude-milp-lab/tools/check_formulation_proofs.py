"""Measure the frozen NDv2 formulation on one split, in an isolated worker per solve."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from milp_lab.evaluation import compare
from milp_lab.orchestrator import load_project
from milp_lab.runner import run_instance
from milp_lab.seed_candidate import load_seed
from milp_lab.storage import apply_proposal, fingerprint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--split", choices=("train", "validation", "test"), default="train")
    args = parser.parse_args()
    project = ROOT / "examples/teccl_allgather_ndv2"
    cases = load_project(project)[args.split]
    config = json.loads((ROOT / ".studio/config.json").read_text(encoding="utf-8"))
    policy = {k: config[k] for k in ("time_limit", "gap_limit", "seeds", "max_slowdown", "min_speedup")}
    if policy["gap_limit"] != 0:
        parser.error("Training check requires gap_limit=0")
    reference = fingerprint(project)
    _, proposal = load_seed(project, reference)
    rows = {"reference": [], "candidate": []}
    with tempfile.TemporaryDirectory() as tmp:
        candidate = apply_proposal(project, Path(tmp) / "candidate", "formulation", proposal)
        report = dict(split=args.split, policy=policy, reference=reference, candidate=fingerprint(candidate),
                      cases=cases, rows=rows)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Reserve the path before starting and retain partial evidence if interrupted.
        args.output.open("x").close()
        for i, case in enumerate(cases):
            for j, seed in enumerate(policy["seeds"]):
                order = ("reference", "candidate") if (i + j) % 2 == 0 else ("candidate", "reference")
                for name in order:
                    folder = project if name == "reference" else candidate
                    r = run_instance(folder, project, case["params"], time_limit=policy["time_limit"],
                                     gap_limit=0, seed=seed)
                    row = {k: v for k, v in r.items() if k not in {"solution", "mapped_solution"}}
                    row.update(instance_id=case["id"], seed=seed)
                    rows[name].append(row)
                    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
                    print(name, case["id"], seed, row["status"], row.get("process_wall_time"), flush=True)
        report[args.split + "_gate"] = compare(rows["reference"], rows["candidate"], policy)
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
