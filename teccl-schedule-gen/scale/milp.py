"""Record wall time and per-horizon SCIP status using the original V3 MILP."""
import gc
import logging
import time
import argparse
from generate import formulation
from simulator import Network, replay
from .suite import suite, OUT, write, check


def solve(spec, seconds):
    start = time.perf_counter()
    net = Network(spec)
    log = []
    for horizon in range(net.lower, net.volume*net.n*int(net.delay.max())+1):
        model = formulation(net, horizon, seconds, feasibility=True)
        model.encode_problem()
        scip = model.model.scip
        status = str(scip.getStatus())
        log.append(dict(h=horizon,status=status,scip_seconds=scip.getSolvingTime(),
                        variables=len(model.model.getVars())))
        if status == "infeasible":
            del scip, model
            gc.collect()
            continue
        schedule = None
        if scip.getBestSol() is not None:
            schedule = [[] for _ in range(horizon)]
            for var in model.model.getVars():
                if var.varName.startswith("flow_") and var.x > .5:
                    s,i,j,c,t = map(int,var.varName.split("_")[1:])
                    schedule[t].append([s,i,j,c])
        elapsed = time.perf_counter()-start
        if schedule:
            if not scip.checkSol(scip.getBestSol(), completely=True, original=True):
                raise RuntimeError("Original SCIP check failed")
            check(spec,schedule)
            replay(net,schedule)
        elif status not in ("timelimit", "memlimit"):
            raise RuntimeError(status)
        return dict(spec=spec,seconds=elapsed,budget=seconds,lower=net.lower,attempts=log,
                    proven_lower=horizon,slots=horizon if schedule else None,schedule=schedule)
    raise RuntimeError("No horizon")


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=float, default=3)
    p.add_argument("--folder",default="milp")
    p.add_argument("--only",choices=[key for key,_ in suite()])
    args = p.parse_args()
    logging.getLogger().setLevel(logging.ERROR)
    solve(next(suite())[1] | dict(nodes=3,links=[[0,1,1,1],[1,2,1,1],[2,0,1,1]]),args.seconds)
    for key,spec in suite():
        if args.only and args.only != key:
            continue
        path=OUT/args.folder/(key+".json")
        if path.exists():
            continue
        print("Starting",key,flush=True)
        row=solve(spec,args.seconds)
        write(path,row)
        print(key,round(row["seconds"],3),row["attempts"],flush=True)
        gc.collect()
