"""Exact TE-CCL plugins. Scores only order actions already admitted by a proof."""
from collections import defaultdict
from heapq import heappush, heappop
import math
from time import perf_counter
from pyscipopt import (Presol,Prop,Sepa,Heur,Branchrule,SCIP_RESULT as R,
                       SCIP_PROPTIMING,SCIP_HEURTIMING)
from operator_dsl import score_function


def graph(meta,params):
    switches=set(meta['switch_indices'])
    dt=meta['epoch_duration']
    ip=params['InstanceParams']
    arcs=defaultdict(dict)
    for i,row in enumerate(meta['capacity']):
        for j,c in enumerate(row):
            if c<=0:continue
            a=meta['alpha'][i][j]/dt
            alpha=math.ceil(a) if a>ip.get('alpha_threshold',.1) else 0
            cap=c*dt
            window=max(1,math.ceil(1/cap))
            # The instantaneous switch output uses no beta or extra slot.
            instant=i in switches and j not in switches and not ip.get('switch_to_gpu_link_on',False)
            arcs[i][j]=(alpha if instant else alpha+window,cap,window)
    return arcs


def arrivals(arcs,s,n,h):
    dist=[h+1]*n
    dist[s]=0
    todo=[(0,s)]
    while todo:
        d,i=heappop(todo)
        if d!=dist[i]:continue
        for j,(cost,_,_) in arcs[i].items():
            if d+cost<dist[j]:
                dist[j]=d+cost
                heappush(todo,(dist[j],j))
    return dist


def identity(v):
    name=v.name.removeprefix('t_').replace('total_demand_','demand_',1)
    kind,_,rest=name.partition('_')
    if kind not in ('flow','buffer','demand'):return None
    parts=rest.split('_')
    if len(parts)!=(5 if kind=='flow' else 4) or not all(x.isdigit() for x in parts):return None
    return kind,tuple(map(int,parts))


class Context:
    def __init__(self,meta,params):
        self.n=meta['nodes']
        self.switch=set(meta['switch_indices'])
        self.gpu=sorted(set(range(self.n))-self.switch)
        self.h=meta['num_epochs']
        self.chunks=params['InstanceParams'].get('num_chunks',1)
        self.arcs=graph(meta,params)
        self.capacity=[max((e[1] for e in self.arcs[i].values()),default=0.) for i in range(self.n)]
        self.degree=[len(self.arcs[i]) for i in range(self.n)]


def measured(fn):
    def callback(self,*args):
        t=perf_counter()
        self.stats['calls']+=1
        try:
            return fn(self,*args)
        except Exception as exc:
            self.stats['errors']+=1
            self.stats['message']=str(exc)[:180]
            return {'result':R.DIDNOTRUN}
        finally:
            self.stats['seconds']+=perf_counter()-t
    return callback


class Reachability(Presol):
    @measured
    def presolexec(self,nrounds,presoltiming):
        if self.done:return {'result':R.DIDNOTRUN}
        self.done=True
        ctx=self.ctx
        dist={s:arrivals(ctx.arcs,s,ctx.n,ctx.h) for s in ctx.gpu}
        ranked=defaultdict(list)
        for v in self.model.getVars(transformed=True):
            ident=identity(v)
            if not ident or not v.isActive() or v.getUbGlobal()<.5:continue
            kind,index=ident
            s,i,*_,t=index
            if s not in dist or kind not in self.actions:continue
            lag=dist[s][i]
            early=lag-t-int(kind=='demand')
            if early>0:
                ranked[(early,lag,i)].append(v)
        def key(index):
            early,lag,i=index
            return self.score(early=early,lag=lag,degree=ctx.degree[i],capacity=ctx.capacity[i])
        fixed=0
        for idx in sorted(ranked,key=key,reverse=True):
            for v in ranked[idx]:
                infeas,changed=self.model.fixVar(v,0)
                if infeas:return {'result':R.CUTOFF,'nnewfixedvars':fixed}
                fixed+=int(changed)
                self.stats['actions']+=int(changed)
                if fixed>=4096:return {'result':R.SUCCESS,'nnewfixedvars':fixed}
        return {'result':R.SUCCESS if fixed else R.DIDNOTFIND,'nnewfixedvars':fixed}


class Inventory(Prop):
    def propinitsol(self):
        self.done=False
        self.edges=[]

    def propresprop(self,*args):return {'result':R.DIDNOTFIND}

    @measured
    def propexec(self,proptiming):
        if self.stats['calls']>24:return {'result':R.DIDNOTRUN}
        ctx=self.ctx
        if not self.done:
            self.done=True
            demands=defaultdict(list)
            buffers={}
            flows=defaultdict(list)
            for v in self.model.getVars(transformed=True):
                ident=identity(v)
                if not ident or not v.isActive():continue
                kind,idx=ident
                if kind=='demand':demands[idx[:-1]].append((idx[-1],v))
                if kind=='buffer':buffers[idx]=v
                if kind=='flow' and idx[1] not in ctx.switch:
                    s,i,j,c,t=idx
                    flows[s,i,c,t].append(v)
            # Ordered implications a <= b. Skip aggregated variables entirely.
            groups=defaultdict(list)
            for (s,i,c),vs in demands.items():
                vs.sort(key=lambda x:x[0])
                for (t,a),(_,b) in zip(vs,vs[1:]):
                    groups[i,t].append((a,b,'forward' in self.actions,'backward' in self.actions))
            if 'inventory' in self.actions:
                for idx,vs in flows.items():
                    if idx in buffers:
                        for f in vs:groups[idx[1],idx[-1]].append((f,buffers[idx],False,True))
            def key(pair):
                i,t=pair
                return self.score(early=ctx.h-t,lag=t,degree=ctx.degree[i],capacity=ctx.capacity[i])
            self.edges=[e for pair in sorted(groups,key=key,reverse=True) for e in groups[pair]][:3000]
        changed=0
        for a,b,forward,back in self.edges:
            if not a.isActive() or not b.isActive():continue
            if forward and a.getLbLocal()>.5 and b.getLbLocal()<.5:
                infeas,ok=self.model.tightenVarLb(b,1)
            elif back and b.getUbLocal()<.5 and a.getUbLocal()>.5:
                infeas,ok=self.model.tightenVarUb(a,0)
            else:continue
            if infeas:return {'result':R.CUTOFF}
            changed+=int(ok)
            self.stats['actions']+=int(ok)
            if changed>=128:break
        return {'result':R.REDUCEDDOM if changed else R.DIDNOTFIND}


class Prefix(Sepa):
    @measured
    def sepaexeclp(self):
        if self.stats['calls']>3:return {'result':R.DIDNOTRUN}
        m=self.model
        ctx=self.ctx
        if not self.done:
            groups=defaultdict(list)
            self.buffers={}
            for var in m.getVars(transformed=False):
                ident=identity(var)
                if not ident:continue
                kind,idx=ident
                if kind=='buffer':self.buffers[idx]=var
                if kind!='flow':continue
                s,i,j,c,t=idx
                if {s,i,j}&ctx.switch or s in (i,j):continue
                if t+ctx.arcs[i][j][0]<=ctx.h:groups[s,i,j,c].append((t,var))
            self.groups={k:sorted(v,key=lambda p:p[0]) for k,v in groups.items()}
            self.done=True
        candidates=[]
        for (s,i,j,c),terms in self.groups.items():
            delay,capacity,_=ctx.arcs[i][j]
            value=0.
            for n,(t,var) in enumerate(terms,1):
                value+=m.getSolVal(None,var)
                if n<2 or value<1e-5:continue
                if ('terminal' if n==len(terms) else 'prefix') not in self.actions:continue
                b=self.buffers[s,i,c,t]
                violation=value-m.getSolVal(None,b)
                if violation<=1e-5:continue
                rank=self.score(violation=violation,width=n+1,capacity=capacity,delay=delay,early=ctx.h-t)
                candidates.append((rank,terms[:n],b))
        self.stats['violations']=self.stats.get('violations',0)+len(candidates)
        added=0
        for _,terms,b in sorted(candidates,key=lambda v:-v[0])[:12]:
            row=m.createEmptyRowSepa(self,'teccl_prefix',lhs=None,rhs=0.,local=False,removable=True)
            try:
                m.cacheRowExtensions(row)
                for _,v in terms:m.addVarToRow(row,m.getTransformedVar(v),1.)
                m.addVarToRow(row,m.getTransformedVar(b),-1.)
                m.flushRowExtensions(row)
                if m.isCutEfficacious(row):
                    cutoff=m.addCut(row)
                    added+=1
                    self.stats['actions']+=1
                    if cutoff:return {'result':R.CUTOFF}
            finally:m.releaseRow(row)
        return {'result':R.SEPARATED if added else R.DIDNOTFIND}


def greedy(ctx,score,relay):
    """Conservative GPU-only multicast. No second solver, no past solutions."""
    ready={(s,s,c):0 for s in ctx.gpu for c in range(ctx.chunks)}
    sent=set()
    used=defaultdict(int)
    for t in range(ctx.h):
        ranked=[]
        for s in ctx.gpu:
            for c in range(ctx.chunks):
                missing={j for j in ctx.gpu if (s,j,c) not in ready}
                if not missing:continue
                for i in (ctx.gpu if relay else [s]):
                    if ready.get((s,i,c),ctx.h+1)>t:continue
                    for j,(delay,cap,w) in ctx.arcs[i].items():
                        if j not in missing or t+delay>ctx.h:continue
                        rank=score(early=ctx.h-t,degree=ctx.degree[j],fanout=len(missing.intersection(ctx.arcs[j])),
                                   remaining=len(missing),delay=delay,capacity=cap)
                        ranked.append((-rank,delay,s,i,j,c,cap,w))
        for _,delay,s,i,j,c,cap,w in sorted(ranked):
            if (s,j,c) in ready:continue
            if sum(used[i,j,u] for u in range(max(0,t-w+1),t+1))>=math.floor(w*cap):continue
            used[i,j,t]+=1
            sent.add((s,i,j,c,t))
            ready[s,j,c]=t+delay
        if len(ready)==len(ctx.gpu)**2*ctx.chunks:return ready,sent
    return None


class Schedule(Heur):
    @measured
    def heurexec(self,heurtiming,nodeinfeasible):
        if self.done or nodeinfeasible:return {'result':R.DIDNOTRUN}
        self.done=True
        plan=greedy(self.ctx,self.score,'relay' in self.actions)
        if not plan:
            self.stats['incomplete']=1
            return {'result':R.DIDNOTFIND}
        ready,sent=plan
        active={(s,i,c,t) for s,i,j,c,t in sent}
        m=self.model
        sol=m.createOrigSol(self)
        try:
            for v in m.getVars(transformed=False):
                ident=identity(v)
                if ident:
                    kind,idx=ident
                    if kind=='flow':value=idx in sent
                    else:value=ready.get(idx[:-1],self.ctx.h+1)<=idx[-1]+int(kind=='demand')
                elif v.name.startswith('aux_var_') and v.name[8:9].isdigit():
                    value=tuple(map(int,v.name.split('_')[2:])) in active
                else:return {'result':R.DIDNOTRUN}
                if value:m.setSolVal(sol,v,1.)
            if not m.checkSol(sol,printreason=False,completely=True,original=True):
                self.stats['rejected']=1
                return {'result':R.DIDNOTFIND}
            accepted=m.trySol(sol,printreason=False,completely=True,free=False)
            self.stats['actions']+=int(accepted)
            return {'result':R.FOUNDSOL if accepted else R.DIDNOTFIND}
        finally:m.freeSol(sol)


class FlowBranch(Branchrule):
    def branchexecext(self,allowaddcons):return {'result':R.DIDNOTRUN}
    def branchexecps(self,allowaddcons):return {'result':R.DIDNOTRUN}

    @measured
    def branchexeclp(self,allowaddcons):
        m=self.model
        ctx=self.ctx
        vs,vals,fracs,n,priority,_=m.getLPBranchCands()
        best=None
        for v,x,f in zip(vs[:min(n,priority)],vals,fracs):
            ident=identity(v)
            if not ident or ident[0] not in self.actions:continue
            kind,idx=ident
            i,t=idx[1],idx[-1]
            lag,cap,_=ctx.arcs[i][idx[2]] if kind=='flow' else (0,ctx.capacity[i],1)
            score=self.score(frac=min(f,1.-f),pseudo=m.getVarPseudocostScore(v,x),early=ctx.h-t,
                             degree=ctx.degree[i],capacity=cap,delay=lag,flow=int(kind=='flow'),
                             demand=int(kind=='demand'),locks=v.getNLocksDown()+v.getNLocksUp())
            if best is None or score>best[0]:best=(score,v)
        if best is None:return {'result':R.DIDNOTRUN}
        m.branchVar(best[1])
        self.stats['actions']+=1
        return {'result':R.BRANCHED}


CLASSES=dict(presol=Reachability,prop=Inventory,sepa=Prefix,heur=Schedule,branch=FlowBranch)


def install(model,params,meta,programs,active):
    ctx=Context(meta,params)
    stats={}
    for k in active:
        op=CLASSES[k]()
        spec=programs[k]
        op.score=score_function(spec['expression'],spec['features'])
        op.actions=set(spec['actions'])
        op.ctx=ctx
        op.done=False
        op.stats=stats[k]=dict(calls=0,actions=0,errors=0,seconds=0.)
        args=(op,'teccl_'+k,'TE-CCL '+k)
        if k=='presol':model.includePresol(*args,priority=10000000,maxrounds=1)
        elif k=='prop':model.includeProp(*args,presolpriority=0,presolmaxrounds=0,
              proptiming=SCIP_PROPTIMING.BEFORELP,priority=10000000,freq=1,delay=False)
        elif k=='sepa':model.includeSepa(*args,priority=10000000,freq=0)
        elif k=='heur':model.includeHeur(*args,dispchar='T',priority=1000000,freq=0,
              timingmask=SCIP_HEURTIMING.BEFORENODE)
        elif k=='branch':model.includeBranchrule(*args,priority=10000000,maxdepth=24,maxbounddist=1.)
    return stats
