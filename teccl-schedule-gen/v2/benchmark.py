"""Paired CPU timing of complete schedules, excluding all post-hoc verification."""
import argparse
import json
import logging
import time
from pathlib import Path
from statistics import median, mean

import torch

from simulator import Network, replay
from .infer import load, run
from .data import read


def stats(rows, name):
    ok = [r for r in rows if r[name]["feasible"]]
    ratios = [r[name]["slots"] / r["opt"] - 1 for r in ok]
    paired = [r for r in ok if r["milp"]["feasible"]]
    def med(seq):
        values = list(seq)
        return median(values) if values else None
    return dict(n=len(rows), feasible=len(ok), optimal=ratios.count(0),
                feasible_rate=len(ok)/len(rows), optimal_rate=ratios.count(0)/len(rows),
                gap_feasible=mean(ratios) if ratios else None,
                ms_feasible=med(r[name]["ms"] for r in ok),
                ms_all_attempts=med(r[name]["ms"] for r in rows),
                paired=len(paired), paired_ms=med(r[name]["ms"] for r in paired),
                paired_milp_ms=med(r["milp"]["ms"] for r in paired),
                paired_speedup=med(r["milp"]["ms"]/r[name]["ms"] for r in paired),
                faster=sum(r[name]["ms"] < r["milp"]["ms"] for r in paired))


def main():
    from compare_direct import direct
    from verify import verify
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("v2/outputs_full"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--stress", type=Path, default=Path("stress32"))
    parser.add_argument("--seconds", type=float, default=3.)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    torch.set_num_threads(1)
    logging.getLogger().setLevel(logging.ERROR)
    model = load(args.out / "selected.pt")
    config = json.loads((args.out / "config.json").read_text())
    datasets = {s: read(args.stress if s == "stress" else args.data, s)
                for s in ["train", "val", "test", "benchmark", "stress"]}
    if config.get("extra"):
        datasets["train"] += read(config["extra"], "train")
    seen = set()
    for split, dataset in datasets.items():
        keys = {r["graph"] for r in dataset}
        if keys & seen:
            raise ValueError("Cross-split graph overlap")
        seen |= keys
    run(model, datasets["val"][0]["spec"], args.seed, "resample")
    modes = ["milp", "raw", "resample"]
    summary, all_rows = {}, []
    with (args.out / "cases.jsonl").open("w") as output:
        for split in ("test", "benchmark", "stress"):
            rows = []
            for number, item in enumerate(datasets[split], 1):
                spec = item["spec"]
                row = dict(split=split, id=number, spec=spec, graph=item["graph"], opt=len(item["schedule"]))
                for name in modes:
                    if name == "milp":
                        start = time.perf_counter()
                        plan, status = direct(spec, args.seconds)
                        ms = (time.perf_counter()-start)*1000
                        result = dict(schedule=plan, slots=len(plan) if plan else None,
                                      feasible=bool(plan), status=status, ms=ms)
                    else:
                        timings = []
                        for repeat in range(args.repeats):
                            start = time.perf_counter()
                            sample = run(model, spec, args.seed, name)
                            timings.append((time.perf_counter()-start)*1000)
                            if repeat and result != sample:
                                raise RuntimeError("Non-reproducible inference")
                            result = sample
                        result["ms"] = median(timings)
                    if result["feasible"]:
                        net = Network(spec)
                        replay(net, result["schedule"])
                        if name != "milp":
                            verify(net, result["schedule"])
                        if result["slots"] < row["opt"] or (name=="milp" and result["slots"] != row["opt"]):
                            raise ValueError("Reference disagrees with measured schedule")
                    row[name] = result
                rows.append(row)
                print(json.dumps(row), file=output, flush=True)
                if number % 10 == 0:
                    print(split, number, flush=True)
            all_rows.extend(rows)
            summary[split] = {name: stats(rows, name) for name in modes}
            print(split, summary[split], flush=True)
    summary["all"] = {name: stats(all_rows, name) for name in modes}
    print("all", summary["all"])
    (args.out / "comparison.json").write_text(json.dumps(dict(settings=vars(args), results=summary),
                                                         default=str, indent=2))


if __name__ == "__main__":
    main()
