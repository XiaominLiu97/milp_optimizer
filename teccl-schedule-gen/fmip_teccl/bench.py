"""Paired, end-to-end evaluation. No labels or reference lengths reach solve()."""
import logging
import time
import hashlib
import json
from statistics import median

import numpy as np
import torch
from pyscipopt import Model, quicksum

from scale.suite import check,write
from simulator import Network,replay
from verify import verify
from value.benchmark import instances
from value.search import solve as gen
from value.critic import load_value
from v2.data import read
from v3.infer import WEIGHTS,load as load_actor
from .core import Graph, Batch, OUT, dfm, InferenceScheduler, load, csr

def ms(start):
    return (time.perf_counter()-start)*1000

@torch.no_grad()
def predict(m,g,guided=True):
    b=Batch([g])
    a=csr(g.a)
    rhs=torch.from_numpy(g.b)[:,None]
    z=dfm.x_0_sample((len(g.v),))
    schedule=InferenceScheduler(12,'cosine')
    for step in range(12):
        t,end=map(float,schedule(step))
        logits=m(b,z,torch.full((len(z),),t))
        p=logits.softmax(1)
        if guided:
            # FMIP discrete guidance. For a fixed horizon the feasibility MILP has zero cost.
            draws=torch.multinomial(p,10,replacement=True).T
            residual=a@draws.T.float()-rhs
            residual[g.nd:].clamp_(min=0)
            energy=50*residual.square().sum(0)
            weights=(-(energy-energy.mean())/(energy.std(unbiased=False)+1e-6)).softmax(0)
            rates=dfm.rate_matrix(draws,z,t,end)
            trans=(rates*weights[:,None,None]).sum(0)*(end-t)
            trans.scatter_(1,z[:,None],0.)
            trans.scatter_(1,z[:,None],1-trans.sum(1,keepdim=True))
            trans.clamp_(0,1)
            trans/=trans.sum(1,keepdim=True)
        else:
            trans=dfm.next_state_probs(p,z,t,end)
        if step==11:
            return trans[:,1].numpy()
        z=torch.multinomial(trans,1).flatten()

def scip_solve(g,p):
    # Same MILP for both methods, except for the predicted Hamming ball.
    m=Model()
    m.hideOutput()
    m.setRealParam('limits/time',3.)
    m.setIntParam('parallel/maxnthreads',1)
    x=[m.addVar(vtype='B') for _ in g.v]
    a=g.a
    idx,coeff=a.indices.tolist(),a.data.tolist()
    for r,(l,u) in enumerate(zip(a.indptr[:-1],a.indptr[1:])):
        expr=quicksum(x[idx[j]] if coeff[j]>0 else -x[idx[j]] for j in range(l,u))
        m.addCons(expr==1 if r<g.nd else expr<=float(g.b[r]))
    if p is not None:
        rank=np.argsort(p,kind='stable')
        n0,n1=int(.30*len(x)),int(.03*len(x))
        m.addCons(quicksum(x[i] for i in rank[:n0])+quicksum(1-x[i] for i in rank[len(x)-n1:])
                  <=int(.1*(n0+n1)))
    m.optimize()
    status=str(m.getStatus())
    sol=m.getBestSol()
    if sol is None:
        if status not in ('timelimit','infeasible'):
            raise RuntimeError(status)
        return None,status
    y=np.array([int(m.getSolVal(sol,v)>.5) for v in x])
    assert g.feasible(y)
    return g.decode(y),status

def solve(spec,m,mode):
    net=Network(spec)
    if mode!='compact':
        torch.manual_seed(42)
    attempts=[]
    for h in range(net.lower,net.lower+3):
        start=time.perf_counter()
        g=Graph(net,h)
        row=dict(h=h,vars=len(g.v),construction=ms(start))
        attempts.append(row)
        p=None
        if mode!='compact':
            start=time.perf_counter()
            p=predict(m,g,mode!='unguided')
            y=(p>.5).astype(int)
            ok=bool(g.feasible(y))
            row.update(net_ms=ms(start),raw_ok=ok)
            if ok:
                row['status']='raw'
                return g.decode(y),attempts
            if mode in ('raw','unguided'):
                row['status']='invalid'
                continue
        start=time.perf_counter()
        plan,status=scip_solve(g,p)
        row.update(status=status,scip_ms=ms(start))
        if plan or status=='timelimit':
            return plan,attempts
        # Infeasible in a trust region cannot prove global infeasibility.
    return None,attempts

def main():
    logging.getLogger().setLevel(logging.ERROR)
    torch.set_num_threads(1)
    m=load()
    actor=load_actor(WEIGHTS)
    critic=load_value()
    methods=['gen','fmip_ps','compact','raw','unguided']
    def run(spec,method):
        if method=='gen':
            return gen(actor,critic,spec,steps=1,width=2,seed=42)
        return solve(spec,m,method)
    cfg=dict(fmip=hashlib.sha256((OUT/'model.pt').read_bytes()).hexdigest(),
             seed=42,steps=12,samples=10,k0=.30,k1=.03,delta=.10,repeats=3)
    warm=read('data','val')[0]['spec']
    for method in methods:
        run(warm,method)
    for i,(split,key,spec,opt) in enumerate(instances(False),1):
        out=OUT/'verified'/(key+'.json')
        if out.exists():
            old=json.loads(out.read_text())
            assert old['config']==cfg and old['spec']==spec
            continue
        result={}
        for rep in range(cfg['repeats']):
            shift=(i+rep)%len(methods)
            for method in methods[shift:]+methods[:shift]:
                start=time.perf_counter()
                plan,info=run(spec,method)
                elapsed=ms(start)
                if method not in result:
                    result[method]=dict(schedule=plan,meta=info,times=[],slots=len(plan) if plan else None)
                row=result[method]
                assert row['schedule']==plan
                row['times'].append(elapsed)
        for method,row in result.items():
            row['ms']=median(row['times'])
            if row['schedule']:
                assert row['slots']>=opt
                check(spec,row['schedule'])
                replay(Network(spec),row['schedule'])
                verify(Network(spec),row['schedule'])
        original=json.loads((OUT.parents[1]/'value'/'outputs'/'main'/(key+'.json')).read_text())
        assert spec==original['spec'] and original['results']['fast']['schedule']==result['gen']['schedule']
        write(out,dict(split=split,key=key,spec=spec,opt=opt,config=cfg,results=result))
        if i%8==0 or i==1:
            print(i,key,{k:(v['slots'],round(v['ms'],1)) for k,v in result.items()})
if __name__=='__main__':
    main()
