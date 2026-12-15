"""Time the frozen V3 decision model on each raw topology without changing inference."""
import argparse
import hashlib
import json
import time
import gc
from pathlib import Path
from statistics import median

import torch
from simulator import Network, replay
from v3.infer import WEIGHTS, run, load
from .suite import suite, OUT, write, check


def measure(spec, model, repeats, seed):
    times = []
    for repeat in range(repeats):
        start = time.perf_counter()
        current = run(model, spec, seed=seed, steps=4)
        times.append(time.perf_counter()-start)
        if repeat and plan != current:
            raise ValueError("Nondeterministic repeat")
        plan = current
    check(spec, plan)
    replay(Network(spec), plan)
    return dict(seconds=median(times), times=times, slots=len(plan), schedule=plan)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--seed",type=int,default=42)
    p.add_argument("--repeats",type=int,default=3)
    args=p.parse_args()
    digest=hashlib.sha256(WEIGHTS.read_bytes()).hexdigest()
    old=json.loads((Path("v3/outputs/comparison.json")).read_text())["settings"]
    if digest != old["weights_sha256"] or old["steps"]!=4:
        raise ValueError("V3 checkpoint mismatch")
    torch.set_num_threads(1)
    model = load(WEIGHTS)
    run(model, json.loads(Path("example.json").read_text()), seed=args.seed,steps=4)
    for key,spec in suite():
        path=OUT/f"flow{args.seed}"/(key+".json")
        if path.exists():
            continue
        print("Starting",key,flush=True)
        baseline=measure(spec,None,1,args.seed)
        flow=measure(spec,model,args.repeats,args.seed)
        write(path,dict(spec=spec,seed=args.seed,hash=digest,steps=4,flow=flow,matching=baseline,
                        lower=Network(spec).lower))
        print(key,"LB",Network(spec).lower,"Flow",flow["slots"],round(flow["seconds"],4),"matching",baseline["slots"],flush=True)
        gc.collect()


if __name__=="__main__":
    main()
