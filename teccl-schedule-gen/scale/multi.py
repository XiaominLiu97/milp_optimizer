"""Bounded, isolated Linux workers for multi-chunk zero-shot tests."""
import argparse
import hashlib
import json
import logging
import os
import resource
import signal
import time
import traceback
from pathlib import Path
from simulator import Network, replay
from .suite import OUT, suite, write, check

ROOT = OUT / "multi"
WALL = 60
MEM_MIB = 2560
SCIP = 3


def cases():
    for c in (2,4,8):
        for name, spec in suite():
            yield f"{name}-c{c}", spec | {"chunks": c}


def worker(method, spec, path, model, progress):
    # Bound private growth above the initialized runtime, including native arrays.
    vsize = int(Path("/proc/self/statm").read_text().split()[0])*os.sysconf("SC_PAGE_SIZE")
    cap = vsize + MEM_MIB * 2**20
    resource.setrlimit(resource.RLIMIT_AS, (cap,cap))
    start = time.perf_counter()
    signal.setitimer(signal.ITIMER_REAL, WALL)
    try:
        if method == "milp":
            row = solve(spec, SCIP)
            row["status"] = "ok" if row["schedule"] else row["attempts"][-1]["status"]
        else:
            plan = rollout(model, spec, progress)
            row = dict(seconds=time.perf_counter()-start, slots=len(plan), schedule=plan,
                       status="ok", seed=42, steps=4, checkpoint=sha)
        signal.setitimer(signal.ITIMER_REAL, 0)
        if row["schedule"]:
            check(spec,row["schedule"])
            replay(Network(spec),row["schedule"])
    except Exception as e:
        signal.setitimer(signal.ITIMER_REAL, 0)
        elapsed = time.perf_counter()-start
        msg = str(e)[:300]
        oom = isinstance(e,MemoryError) or any(s in msg.lower() for s in
              ("allocate memory","out of memory","bad_alloc","can't allocate","not enough memory",
               "insufficient memory"))
        row = dict(status="memory" if oom else "error", detail=msg, seconds=elapsed)
        if not oom:
            traceback.print_exc()
    row["rss_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024
    write(path, row)


if __name__ == "__main__":
    from multiprocessing import RawArray
    p = argparse.ArgumentParser()
    p.add_argument("method", choices=["milp","v3"])
    p.add_argument("--jobs", type=int, default=4,choices=range(1,5))
    p.add_argument("--only")
    p.add_argument("--extended",action="store_true",help="Retest SCIP timeouts under the common wall limit")
    p.add_argument("--long-flow",action="store_true",help="Diagnostic rerun of V3 timeouts at <=128 global chunks or on rings")
    args = p.parse_args()
    if args.extended:
        if args.method != "milp":
            p.error("--extended applies only to milp")
        SCIP = WALL
    if args.long_flow:
        if args.method != "v3":
            p.error("--long-flow applies only to v3")
        WALL = 180
    logging.getLogger().setLevel(logging.ERROR)
    model = None
    warm = next(cases())[1] | dict(nodes=3,links=[[0,1,1,1],[1,2,1,1],[2,0,1,1]])
    if args.method == "milp":
        from .milp import solve
        solve(warm,SCIP)
    else:
        import torch
        from v3.infer import WEIGHTS, load
        from .multi_flow import rollout
        torch.set_num_threads(1)
        sha = hashlib.sha256(WEIGHTS.read_bytes()).hexdigest()
        model = load(WEIGHTS)
        rollout(model,warm,[0,0])
    active = {}
    pending = [(k,s) for k,s in cases() if not args.only or args.only in k]
    if args.long_flow:
        pending = [(k,s) for k,s in pending if s["chunks"]*s["nodes"]<=128 or s["name"]=="ring"]
        pending.sort(key=lambda pair: (pair[1]["nodes"],pair[1]["name"] not in ("directed-A","directed-B","grid")))
    while pending or active:
        while pending and len(active)<args.jobs:
            key,spec = pending.pop(0)
            path = ROOT/args.method/(key+".json")
            if args.extended:
                if json.loads(path.read_text())["status"] != "timelimit":
                    continue
                path = ROOT/"milp60"/path.name
            if args.long_flow:
                if json.loads(path.read_text())["status"] != "wall":
                    continue
                path = ROOT/"v3_180"/path.name
            if path.exists():
                continue
            progress = RawArray("i",2)
            path.parent.mkdir(exist_ok=True,parents=True)
            stderr = path.with_suffix(".stderr")
            tmp = path.with_suffix(".work")
            if tmp.exists():
                raise RuntimeError(f"Inspect stale run {tmp}")
            started = time.perf_counter()
            pid = os.fork()
            if pid==0:
                try:
                    with stderr.open("wb") as err:
                        os.dup2(err.fileno(),2)
                    worker(args.method,spec,tmp,model,progress)
                except BaseException:
                    traceback.print_exc()
                    os._exit(1)
                os._exit(0)
            active[pid] = (key,spec,path,tmp,started,progress)
        if not active:
            break
        pid,code,usage = os.wait4(-1,0)
        key,spec,path,tmp,started,progress = active.pop(pid)
        stderr = path.with_suffix(".stderr")
        diagnostics = stderr.read_text(errors="replace") if stderr.exists() else ""
        if not diagnostics:
            stderr.unlink(missing_ok=True)
        if os.WIFEXITED(code) and os.WEXITSTATUS(code)==0:
            row = json.loads(tmp.read_text())
            tmp.unlink()
        elif os.WIFSIGNALED(code) and os.WTERMSIG(code)==signal.SIGALRM:
            row = dict(status="wall",seconds=WALL)
        else:
            row = dict(status="error", exit=os.waitstatus_to_exitcode(code),
                       seconds=time.perf_counter()-started)
            if row["exit"]==-signal.SIGABRT and "std::bad_alloc" in diagnostics:
                row.update(status="memory",detail="std::bad_alloc")
        row.update(spec=spec,method=args.method,lower=Network(spec).lower,
                   wall=WALL,memory_mib=MEM_MIB,scip_limit=SCIP if args.method=="milp" else None,
                   progress=progress[:],peak_rss_mib=usage.ru_maxrss/1024)
        if args.method=="v3":
            row.update(checkpoint=sha, seed=42, steps=4)
        print(key,row["status"],round(row["seconds"],3),row.get("slots"),progress[:],
              int(row["peak_rss_mib"]),flush=True)
        write(path,row)
