"""Train only on expert trajectories and frozen-policy rollouts on training graphs."""
import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn

from simulator import Network, State
from v2.data import read
from v3.infer import WEIGHTS, load, run
from scale.suite import check, write

OUT = Path(__file__).resolve().parent / "outputs"


def features(state):
    """A proof lower bound and permutation-invariant statistics. No target or optimum."""
    net = state.net
    wait = np.maximum(state.eta - state.t, 0)
    missing = np.isinf(wait)
    pending = np.where(missing, 0, wait)
    need = missing.sum(1)
    # Earliest arrival from any ready or in-flight copy ignoring contention.
    # A scheduled arrival cannot be replaced by another send.
    eta = (wait[:, None, :] + net.dist[:, :, None]).min(0)
    eta = np.where(missing, eta, pending)
    lat = eta.max(1)
    # Remaining unscheduled receptions must fit residual incoming link capacities.
    horizon = int(lat.max())
    while np.any(need > (net.cap * np.maximum(0,horizon+1-net.delay)).sum(0)):
        horizon += 1
    if state.t == 0:
        assert horizon == net.lower
    # Auxiliary features for ranking partial schedules with equal lower bounds.
    h = max(1,horizon)
    inc = net.cap.sum(0)
    slack = (net.cap * np.maximum(0,horizon+1-net.delay)).sum(0)-need
    i,j = np.nonzero(net.cap)
    ready = wait==0
    can = ready[i] & missing[j]
    available = np.minimum(net.cap[i,j],can.sum(1))
    next_rx = np.bincount(j,weights=available,minlength=net.n)
    copies = ready.sum(0)
    raw = [net.n/8,net.chunks/3,horizon/8,missing.mean(),(pending>0).mean(),
           float((pending==h).mean()), (eta==h).mean(), eta.mean()/h,
           (lat==h).mean(), (slack==0).mean(), (next_rx<np.minimum(need,inc)).mean(),
           float((copies==1).mean()), can.mean(), np.mean(net.delay[i,j]-1)]
    for a in (lat/h, need/inc/h, slack/inc/h, next_rx/inc, copies/net.n,
              eta.max(0)/h, eta.mean(1)/h, pending.max(1)/h):
        raw.extend([a.min(),a.max(),a.mean(),a.std()])
    return horizon,np.asarray(raw,np.float32)


class Value(nn.Module):
    def __init__(self,d):
        super().__init__()
        self.layers=nn.Sequential(nn.Linear(d,64),nn.SiLU(),nn.Linear(64,32),
                                  nn.SiLU(),nn.Linear(32,1),nn.Softplus())
        self.register_buffer('mu',torch.zeros(d))
        self.register_buffer('scale',torch.ones(d))

    def forward(self,x):
        return self.layers(((x-self.mu)/self.scale).clamp(-6,6)).flatten()


def load_value(path=OUT/'critic.pt'):
    payload=torch.load(path,weights_only=True,map_location='cpu')
    if payload['policy'] != hashlib.sha256(WEIGHTS.read_bytes()).hexdigest():
        raise ValueError("Frozen actor changed")
    m=Value(payload['d'])
    m.load_state_dict(payload['weights'])
    return m.eval()


def examples(records,actor):
    features_all,targets,low=[],[],[]
    # Different continuations from the same state: learn expected rollout length.
    for idx,item in enumerate(records):
        spec=item['spec']
        net=Network(spec)
        for plan in (item['schedule'],run(actor,spec,seed=42,steps=1),
                     run(actor,spec,seed=10000+idx,steps=1)):
            check(spec,plan)
            state=State(net)
            for t,actions in enumerate(plan):
                lb,x=features(state)
                assert 0<lb<=len(plan)-t
                features_all.append(x)
                targets.append(len(plan)-t-lb)
                low.append(lb)
                state.step(actions)
            assert state.done
    return torch.from_numpy(np.stack(features_all)),torch.tensor(targets,dtype=torch.float32),low


def train():
    torch.set_num_threads(1)
    torch.manual_seed(42)
    train_rows=read('data','train')+read('v2/extra','train')
    val_rows=read('data','val')
    assert len(set(r['graph'] for r in train_rows+val_rows))==640
    actor=load(WEIGHTS)
    t0=time.perf_counter()
    x,y,_=examples(train_rows,actor)
    a,b,_=examples(val_rows,actor)
    t1=time.perf_counter()
    print('Prepared',len(x),len(a),'states in',round(t1-t0,2),'s',flush=True)
    model=Value(x.shape[1])
    model.mu.copy_(x.mean(0))
    model.scale.copy_(x.std(0).clamp_min(.04))
    optimizer=torch.optim.AdamW(model.parameters(),lr=.002,weight_decay=.001)
    history=[]
    best=float('inf')
    OUT.mkdir(exist_ok=True,parents=True)
    sha=hashlib.sha256(WEIGHTS.read_bytes()).hexdigest()
    for epoch in range(1,61):
        model.train()
        for ix in torch.randperm(len(x)).split(128):
            loss=(model(x[ix])-y[ix]).square().mean()
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()
        model.eval()
        with torch.no_grad():
            err=model(a)-b
            score=float(err.square().mean().sqrt())
            row=dict(epoch=epoch,train_rmse=float((model(x)-y).square().mean().sqrt()),
                     val_rmse=score,val_mae=float(err.abs().mean()))
            history.append(row)
            if score<best:
                best=score
                selected=row
                torch.save(dict(policy=sha,d=x.shape[1],weights=model.state_dict()),OUT/'critic.pt')
    meta=dict(train_graphs=len(train_rows),val_graphs=len(val_rows),train_states=len(x),
              validation_states=len(a),seed=42,training_seconds=time.perf_counter()-t1,
              preparation_seconds=t1-t0,weights_sha256=sha,
              params=sum(w.numel() for w in model.parameters()),selected=selected,
              bound_only_val_rmse=float(b.square().mean().sqrt()),
              bound_only_val_mae=float(b.mean()))
    print(json.dumps(meta),flush=True)
    write(OUT/'training.json',dict(meta=meta,history=history))


if __name__=='__main__':
    train()
