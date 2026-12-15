"""Optimality certificates, never used as model inputs or MILP warm starts."""
import json
from math import ceil
import numpy as np
from scipy.optimize import linear_sum_assignment
from simulator import Network, replay, State
from v3.project import Slot
from .suite import suite, OUT, check, write


def lower_bound(spec):
    # Compute the earliest possible arrival ignoring congestion independently
    # from the simulator. Then impose each receiver's incoming capacity bound.
    n = spec["nodes"]
    d = np.full((n,n), 10**6, dtype=int)
    np.fill_diagonal(d,0)
    for i,j,cap,lat in spec["links"]:
        d[i,j] = lat
    for i in range(n):
        d = np.minimum(d,d[:,i:i+1]+d[i:i+1,:])
    lower = int(d.max())
    for dest in range(n):
        links=[(c,lat) for i,j,c,lat in spec["links"] if j==dest]
        # Per-edge cumulative capacity, with a final arrival at t=lower allowed.
        while sum(c*max(0,lower-lat+1) for c,lat in links)<(n-1)*spec["chunks"]:
            lower+=1
    return lower


def translated(spec, lb):
    """Translation-invariant spanning trees on the torus and the hypercube.

    All origins follow translated copies of one rooted dissemination schedule.
    Using each link direction at most once per slot in the base tree makes
    all translated transmissions edge-disjoint in that slot.
    """
    n=spec["nodes"]
    if spec["name"]=="cube":
        def add(a,b):
            return a^b
    else:
        width=4 if n==16 else 8
        def add(a,b):
            return ((a//width+b//width)%(n//width))*width + (a+b)%width
    directions=[j for i,j,c,d in spec["links"] if i==0]
    rng=np.random.default_rng(20261214)
    for _ in range(64):
        known={0}
        plan=[]
        for t in range(lb):
            target={}
            weight=np.zeros((len(directions), n))
            for k,direction in enumerate(directions):
                for sender in sorted(known):
                    dest=add(sender,direction)
                    if dest not in known:
                        target[k,dest]=sender
                        weight[k,dest]=n+1+rng.random()
            actions=[]
            for k,v in zip(*linear_sum_assignment(weight,maximize=True)):
                if weight[k,v]>0:
                    u=target[k,v]
                    known.add(int(v))
                    actions.extend([[s,add(s,u),add(s,int(v)),0] for s in range(n)])
            plan.append(actions)
        if len(known)==n:
            return plan
    return None


def witness(spec, lb):
    if spec["name"] in ("cube","torus"):
        plan=translated(spec,lb)
        if plan:
            return plan,"translated_tree"
    # Independent feasible certificates only. Zero-shot outputs remain frozen.
    rng=np.random.default_rng(20261214)
    net=Network(spec)
    best=None
    for trial in range(120):
        state=State(net)
        plan=[]
        while not state.done and len(plan)<lb:
            slot=Slot(state)
            s,i,j,c=slot.actions.T
            count=np.isfinite(state.eta[:,s]).sum(axis=0)
            p=(1-(net.delay[i,j]-1)/3-count/(3*net.n)+rng.random(slot.size)/4)/1.25
            if trial%2:
                p=rng.random(slot.size)
            sends=slot.actions[slot.project(p)].tolist()
            state.step(sends)
            plan.append(sends)
        if state.done:
            return plan,"independent_matching_witness"
    return best,None


def main():
    for key,spec in suite():
        folder=OUT/"proof"
        lb=lower_bound(spec)
        net=Network(spec)
        if net.lower!=lb:
            raise ValueError("Lower bounds disagree")
        method=None
        path=OUT/"flow42"/(key+".json")
        if path.exists():
            row=json.loads(path.read_text())
            if row["spec"]!=spec:
                raise ValueError("Graph mismatch")
            for m in ("flow","matching"):
                if row[m]["slots"]==lb:
                    solution=row[m]["schedule"]
                    method=m
                    break
        if not method:
            solution,method=witness(spec,lb)
        if solution:
            check(spec,solution)
            replay(net,solution)
            if len(solution)!=lb:
                raise ValueError("Bound is not tight")
        print(key,lb,method,flush=True)
        write(folder/(key+".json"), dict(spec=spec,lower=lb,method=method,schedule=solution))


if __name__=="__main__":
    main()
