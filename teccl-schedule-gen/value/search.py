"""Fixed-noise V3 action proposals and an anytime, lower-bound-pruned beam."""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch

from simulator import Network, State, replay
from scale.suite import check, write
from v2.data import single
from v3.infer import WEIGHTS, load, run
from v3.project import Slot
from .critic import features, load_value


def advance(state, actions):
    new=object.__new__(State)
    new.net,new.t,new.eta=state.net,state.t,state.eta.copy()
    new.step(actions)
    return new


def scores(actor,state,slot,z0,steps):
    x,links,nodes,indices,rel,mask=single(state,slot.actions)
    ctx=actor.graph(x,links,nodes,indices,rel)
    z=torch.from_numpy(z0)
    for k in range(steps):
        t=z.new_full((1,1),k/steps)
        p=actor.predict(ctx,rel,mask,z,t).sigmoid().numpy()[0]
        if k==0:
            initial=p
        chosen=slot.project(p)
        if k+1<steps:
            endpoint=torch.from_numpy(chosen).unsqueeze(0).float().mul_(2).sub_(1)
            z=z+(endpoint-z)/(steps-k)
    return chosen,initial


def alternatives(slot,p,count):
    """Diverse whole-slot integral assignments. No redraws, no per-edge decisions."""
    if not slot.size:
        yield []
        return
    used=np.zeros(slot.size)
    seen=set()
    for k in range(count):
        adjusted=(p+0.22*(k-used))/(1+0.22*k)
        choice=slot.project(np.clip(adjusted,0.,1.))
        used+=choice
        token=choice.tobytes()
        if token not in seen:
            seen.add(token)
            yield slot.actions[choice].tolist()


@torch.inference_mode()
def solve(actor,critic,spec,*,steps=1,seed=42,width=2,branches=4,budget_ms=None):
    """Obtain an incumbent before applying the optional total time cutoff to search.

    Width limits live states. The critic ranks only; never used as proof.
    When steps=4 the incumbent exactly follows V3 under the same seed.
    """
    if min(steps,branches)<1 or width<0 or (budget_ms is not None and budget_ms<0):
        raise ValueError('invalid search parameters')
    start=time.perf_counter()
    deadline=float('inf') if budget_ms is None else start+budget_ms/1000
    net=Network(spec)
    state=State(net)
    rng=np.random.default_rng(seed)
    trace,cache,noises=[],[],[]
    calls=0
    while not state.done:
        if state.t>=net.volume*net.n*int(net.delay.max()):
            raise RuntimeError('progress invariant violated')
        slot=Slot(state)
        z=rng.standard_normal((1,slot.size),dtype=np.float32)
        noises.append(z)
        if slot.size:
            mask,p=scores(actor,state,slot,z,steps)
            actions=slot.actions[mask].tolist()
            calls+=steps
        else:
            actions,p=[],None
        cache.append((state.eta.copy(),p))
        state.step(actions)
        trace.append(actions)
    incumbent=trace
    meta=dict(initial_slots=len(trace),lower=net.lower,ranked=0,expanded=0,pruned=0,
              beams=0,stop='beam_exhausted')
    def finish(reason):
        meta.update(stop=reason,actor_calls=calls,certified=len(incumbent)==net.lower)
        return incumbent,meta
    if len(trace)==net.lower:
        return finish('lower_bound')
    if not width:
        return finish('no_search')
    beam=[(State(net),[])]
    while beam:
        pool={}
        meta['beams']+=1
        for state,path in beam:
            if time.perf_counter()>=deadline:
                return finish('budget')
            meta['expanded']+=1
            slot=Slot(state)
            base,p=cache[state.t]
            if slot.size and not np.array_equal(base,state.eta):
                # Use the incumbent noise vector for this depth, deterministically
                # extending it when a new state has a longer candidate list.
                z=noises[state.t]
                if z.size<slot.size:
                    extra=np.random.default_rng([seed,state.t,99]).standard_normal(
                        (1,slot.size-z.size),dtype=np.float32)
                    z=np.concatenate([z,extra],axis=1)
                _,p=scores(actor,state,slot,z[:,:slot.size],1)
                calls+=1
            for actions in alternatives(slot,p,branches):
                child=advance(state,actions)
                if child.done:
                    if child.t<len(incumbent):
                        incumbent=path+[actions]
                    if child.t==net.lower:
                        return finish('lower_bound')
                    continue
                # States with the same waiting times have identical possible futures.
                key=np.maximum(0,child.eta-child.t).tobytes()
                if key in pool:
                    continue
                lb,x=features(child)
                if child.t+lb>=len(incumbent):
                    meta['pruned']+=1
                    continue
                pool[key]=(child,path+[actions],lb,x)
        if not pool:
            break
        candidates=list(pool.values())
        rank=np.asarray([a[2] for a in candidates],dtype=float)
        if critic is not None:
            rank+=critic(torch.from_numpy(np.stack([a[3] for a in candidates]))).numpy()
            meta['ranked']+=len(rank)
        beam=[candidates[i][:2] for i in np.argsort(rank,kind='stable')[:width]]
    return finish('beam_exhausted')


def guarded(actor,critic,spec,*,seed=42,width=2,branches=4):
    """A fast certificate obviates the baseline. Otherwise compare full V3."""
    plan,meta=solve(actor,critic,spec,seed=seed,width=width,branches=branches)
    meta.update(compared_v3=False,kept_v3=False)
    if not meta['certified']:
        other=run(actor,spec,seed=seed,steps=4)
        meta['compared_v3']=True
        if len(other)<len(plan):
            plan=other
            meta['kept_v3']=True
            meta['certified']=len(plan)==meta['lower']
        meta['stop']='compared_v3'
    return plan,meta


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--spec',type=Path,default=Path('example.json'))
    p.add_argument('--out',type=Path)
    p.add_argument('--steps',type=int,default=1)
    p.add_argument('--width',type=int,default=2)
    p.add_argument('--branches',type=int,default=4)
    p.add_argument('--budget-ms',type=float)
    p.add_argument('--guard',action='store_true')
    args=p.parse_args()
    torch.set_num_threads(1)
    data=json.loads(args.spec.read_text(encoding='utf-8-sig'))
    spec=data.get('spec',data)
    actor=load(WEIGHTS)
    value=load_value()
    start=time.perf_counter()
    if args.guard:
        if args.budget_ms is not None or args.steps!=1:
            p.error('--guard uses one initial step without a wall cutoff')
        plan,meta=guarded(actor,value,spec,width=args.width,branches=args.branches)
    else:
        plan,meta=solve(actor,value,spec,steps=args.steps,width=args.width,
                        branches=args.branches,budget_ms=args.budget_ms)
    meta['elapsed_ms']=(time.perf_counter()-start)*1000
    check(spec,plan)
    replay(Network(spec),plan)
    print(json.dumps(dict(slots=len(plan),**meta)))
    if args.out:
        write(args.out,dict(spec=spec,slots=len(plan),schedule=plan,meta=meta))
