"""Exact flow-only MILP after substituting the cumulative arrival variables."""
from pathlib import Path
import numpy as np
import scipy.sparse as sp
import torch
from torch import nn
from fmip.utils.flow_scheduler import DiscreteFlow, InferenceScheduler
from simulator import Network

OUT=Path(__file__).parent/'outputs'
dfm=DiscreteFlow(2,'uniform')
def csr(a):
    a=a.tocsr()
    return torch.sparse_csr_tensor(torch.from_numpy(a.indptr),torch.from_numpy(a.indices),
                                   torch.from_numpy(a.data),size=a.shape)

class Graph:
    def __init__(self,net,h):
        self.h=h
        # Transmission (s,i,j,c,t). Exclude impossible early sends and late arrivals.
        n=net.n
        s,e,c,t=np.indices((n,len(net.spec['links']),net.chunks,h)).reshape(4,-1)
        i,j,k,d=np.asarray(net.spec['links'])[e].T
        legal=(s!=j)&(t>=net.dist[s,i])&(t+d<=h)
        s,i,j,c,t,k,d,e=[x[legal] for x in (s,i,j,c,t,k,d,e)]
        self.moves=np.stack([s,i,j,c,t],axis=1)
        self.arrival=t+d
        count=len(s)
        ready=net.dist[s,i]
        self.v=np.stack([t/h,(t+d)/h,(s==i),d/2,k/2,ready/h,(t-ready)/h,
                        net.dist[s,j]/h,(t+d-net.dist[s,j])/h,net.cap.sum(0)[j]/8,
                        net.volume/net.cap.sum(0)[j]/h,np.full(count,h/10)],axis=1).astype('f')
        # Each non-local demand receives exactly once.
        dest=(s*(n-1)+j-(j>s))*net.chunks+c
        self.nd=n*net.volume
        cols=np.arange(count)
        rows=[dest]
        colids=[cols]
        vals=[np.ones(count,'f')]
        _,first,capid=np.unique(e*h+t,return_index=True,return_inverse=True)
        rows.append(capid+self.nd)
        colids.append(cols)
        vals.append(np.ones(count,'f'))
        offset=self.nd+len(first)
        # Forward only copies arriving no later than the start of this slot.
        fwd=cols[s!=i]
        rows.append(offset+np.arange(len(fwd)))
        colids.append(fwd)
        vals.append(np.ones(len(fwd),'f'))
        address=((s*n+j)*net.chunks+c)
        # Group all predecessor deliveries, one lookup per possible incoming edge.
        lookup=np.full((n*n*net.chunks,h+1,n),-1,dtype=int)
        lookup[address,t+d,i]=cols
        key=(s[fwd]*n+i[fwd])*net.chunks+c[fwd]
        src=lookup[key]
        rr,arr,prev=np.nonzero((src>=0)&(np.arange(h+1)[None,:,None]<=t[fwd,None,None]))
        rows.append(offset+rr)
        colids.append(src[rr,arr,prev])
        vals.append(-np.ones(len(rr),'f'))
        self.a=sp.csr_matrix((np.concatenate(vals),(np.concatenate(rows),np.concatenate(colids))),
                             shape=(offset+len(fwd),count))
        self.b=np.concatenate([np.ones(self.nd),k[first],np.zeros(len(fwd))]).astype('f')
        self.r=np.stack([np.arange(len(self.b))<self.nd,self.b,np.diff(self.a.indptr)/10,
                         np.arange(len(self.b))>=offset],1).astype('f')
    def labels(self,plan):
        lookup={tuple(m):i for i,m in enumerate(self.moves.tolist())}
        y=np.zeros(len(lookup),'f')
        for t,slot in enumerate(plan):
            for move in slot:
                y[lookup[(*move,t)]]=1
        assert self.feasible(y)
        return y
    def feasible(self,y):
        slack=self.a@y-self.b
        return (slack[:self.nd]==0).all() and (slack[self.nd:]<=0).all()
    def decode(self,y):
        # Count the last arrival even when a trailing slot has only in-flight data.
        schedule=[[] for _ in range(int(self.arrival[np.flatnonzero(y)].max()))]
        for *move,t in self.moves[np.flatnonzero(y)].tolist():
            schedule[t].append(move)
        return schedule

class Batch:
    def __init__(self,gs):
        self.v=torch.from_numpy(np.concatenate([g.v for g in gs]))
        self.r=torch.from_numpy(np.concatenate([g.r for g in gs]))
        self.ids=torch.from_numpy(np.repeat(np.arange(len(gs)),[len(g.v) for g in gs]))
        self.n=len(gs)
        a=sp.block_diag([g.a for g in gs],format='csr') if len(gs)>1 else gs[0].a
        # Normalized signed messages, preserving the sign of each coefficient.
        scale=1/np.sqrt(np.maximum(1,np.diff(a.indptr))).astype('f')
        b=a.multiply(scale[:,None]).tocsr()
        self.A=csr(b)
        self.AT=csr(b.T)
        if hasattr(gs[0],'y'):
            self.y=torch.from_numpy(np.concatenate([g.y for g in gs])).long()

class Net(nn.Module):
    def __init__(self,w=32,layers=3):
        super().__init__()
        self.var=nn.Linear(15,w)
        self.row=nn.Linear(4,w)
        self.up=nn.ModuleList([nn.Sequential(nn.Linear(2*w,w),nn.LayerNorm(w),nn.SiLU())
                               for _ in range(2*layers)])
        self.head=nn.Sequential(nn.Linear(w,w),nn.SiLU(),nn.Linear(w,2))
    def forward(self,b,xt,t):
        v=self.var(torch.cat([b.v,xt[:,None].float(),t[:,None],(t*xt)[:,None]],1))
        r=self.row(b.r)
        for k in range(0,len(self.up),2):
            r=r+self.up[k](torch.cat([r,b.A@v],1))
            v=v+self.up[k+1](torch.cat([v,b.AT@r],1))
        return self.head(v)

def load():
    model=Net()
    model.load_state_dict(torch.load(OUT/'model.pt',map_location='cpu',weights_only=True))
    return model.eval()
