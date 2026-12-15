"""Offline optimum certificates. No witness is passed to either timed method."""
import json
import numpy as np
from scipy.optimize import linear_sum_assignment
from simulator import Network, State, replay
from .certify import lower_bound
from .suite import check, write
from .multi import ROOT, cases


def cycle(spec):
    n,c = spec["nodes"],spec["chunks"]
    if spec["name"]=="ring":
        order = list(range(n))
    else:
        w = 4 if n==16 else 8
        order = [0]
        for r in range(n//w):
            row = list(range(r*w+1,(r+1)*w))
            order.extend(row[::-1] if r%2 else row)
        order.extend(range(n-w,0,-w))
    assert sorted(order)==list(range(n)) and c%2==0
    plan=[]
    for a in range(0,c,2):
        for t in range(n-1):
            hop = t if t<n//2 else t-n//2
            slot=[]
            for s in range(n):
                for direction in (-1,1):
                    chunk=a+int((direction==-1) ^ (t>=n//2))
                    slot.append([order[s],order[(s+direction*hop)%n],
                                 order[(s+direction*(hop+1))%n],chunk])
            plan.append(slot)
    return plan


def translated(spec,lb):
    n,c = spec["nodes"],spec["chunks"]
    w = 4 if n==16 else 8
    def shift(x,d):
        if spec["name"]=="cube":
            return x^d
        return ((x//w+d//w)%(n//w))*w+(x+d)%w
    directions=[j for i,j,_,_ in spec["links"] if i==0]
    rng=np.random.default_rng(20261214)
    for _ in range(50):
        known=set(range(c))
        plan=[]
        for t in range(lb):
            weight=np.zeros((len(directions),n*c))
            parent={}
            for k,d in enumerate(directions):
                for u in sorted(known):
                    v=shift(u//c,d)*c+u%c
                    if v not in known:
                        weight[k,v]=n+1+rng.random()
                        parent[k,v]=u//c
            slot=[]
            for k,v in zip(*linear_sum_assignment(weight,maximize=True)):
                if weight[k,v]:
                    v=int(v)
                    known.add(v)
                    slot.extend([[s,shift(s,parent[k,v]),shift(s,v//c),v%c] for s in range(n)])
            if (lb-t-1)*len(directions)<n*c-len(known):
                break
            plan.append(slot)
        if len(known)==n*c:
            return plan


def directed(net,lb):
    rng=np.random.default_rng(20261214)
    incoming = [np.repeat(np.arange(net.n),net.cap[:,j]) for j in range(net.n)]
    for _ in range(12):
        state=State(net)
        plan=[]
        for t in range(lb):
            copies=np.isfinite(state.eta).sum(0)
            slot=[]
            for j,senders in enumerate(incoming):
                avail=(state.eta[senders]<=t) & np.isinf(state.eta[j])
                delay=net.delay[senders,j,None]
                score=10-delay-copies/net.n+rng.random(avail.shape)*.6
                score[~avail | (delay+t>lb)]=0
                for a,p in zip(*linear_sum_assignment(score,maximize=True)):
                    if score[a,p]>0:
                        slot.append([int(p)//net.chunks,int(senders[a]),j,int(p)%net.chunks])
            state.step(slot)
            plan.append(slot)
            if state.done:
                return plan


def prove(key,spec):
    lb=lower_bound(spec)
    net=Network(spec)
    assert net.lower==lb
    path=ROOT/"proof"/(key+".json")
    if path.exists():
        row=json.loads(path.read_text())
        assert row["spec"]==spec and row["lower"]==lb
        plan,method=row["schedule"],row["method"]
    else:
        if spec["name"] in ("ring","grid"):
            method="cycle"
            plan=cycle(spec)
        elif spec["name"] in ("cube","torus"):
            method="translated"
            plan=translated(spec,lb)
        else:
            method="offline_matching"
            plan=directed(net,lb)
    if not plan or len(plan)!=lb:
        raise ValueError("Missing optimum certificate: "+key)
    check(spec,plan)
    replay(net,plan)
    if not path.exists():
        write(path,dict(spec=spec,lower=lb,schedule=plan,method=method))
    return lb


if __name__=="__main__":
    for key,spec in cases():
        print(key,prove(key,spec))
