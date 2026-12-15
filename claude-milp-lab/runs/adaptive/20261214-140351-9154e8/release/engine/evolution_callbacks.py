"""The only bridge from generated kernels to SCIP. All proposed inferences checked here."""
from collections import defaultdict
from time import perf_counter
from pyscipopt import (Eventhdlr,Prop,Sepa,Branchrule,SCIP_RESULT as R, SCIP_PROPTIMING,SCIP_EVENTTYPE as EVT)
from teccl_plugins import Context,identity,measured
from evolution_kernel import compile_algorithm,valid_bound

CHANGE=EVT.LBTIGHTENED|EVT.UBTIGHTENED

class Policy:
    """One instance per operator and solve, without cross-instance state."""
    def __init__(self,ctx,name,gate):
        self.kind={'prop':1,'sepa':2,'branch':3}[name]
        self.gate=gate
        self.stale=0
        self.prior_lp=0
        self.previous=None
        links=[arc for edges in ctx.arcs.values() for arc in edges.values()]
        self.structure=(ctx.chunks,ctx.h,min(a[1] for a in links),max(a[0] for a in links))

    def decide(self,m,stats,available):
        if self.previous is not None:
            self.stale=self.stale+1 if self.previous==stats['actions'] else 0
            self.previous=None
        lp=m.getNLPIterations()
        n=m.getNNodes()
        depth=m.getDepth()
        inc=int(m.getNSols()>0)
        count=stats['opportunities']+1
        stats['opportunities']=count
        state=(self.kind,depth,n,lp,available,inc,min(1.,m.getGap()) if inc else 1.,
               count,stats['enabled'],stats['actions'],*self.structure,max(0,lp-self.prior_lp),self.stale)
        self.prior_lp=lp
        effort=self.gate([state]) if self.gate else 8
        if type(effort)!=int or not 0<=effort<=8:raise ValueError('Invalid effort')
        if effort:
            stats['enabled']+=1
            self.previous=stats['actions']
        else:stats['skipped']+=1
        stats['tree_enabled' if effort else 'tree_skipped']+=int(depth>0)
        trace=stats['trace']
        if len(trace)<12 or (len(trace)<24 and (depth>0 or effort!=trace[-1][-1])):
            trace.append([depth,n,lp,available,inc,round(state[6],5),stats['actions'],self.stale,effort])
        return effort

class Watch(Eventhdlr):
    def eventinitsol(self):
        self.dirty=set()
        self.incidence=defaultdict(list)
        self.watched={}
        self.rows=[]
        t0=perf_counter()
        try:
            ctx=self.ctx
            buf={}
            flows=defaultdict(list)
            for v in self.model.getVars(transformed=True):
                if not v.isActive():continue
                info=identity(v)
                if not info:continue
                k,idx=info
                if k=='buffer':buf[idx]=v
                elif k=='flow':
                    s,i,j,c,t=idx
                    if s==i or {s,i,j}&ctx.switch:continue
                    if t+ctx.arcs[i][j][0]<=ctx.h:flows[s,i,j,c].append((t,v))
            for (s,i,j,c),items in flows.items():
                # sum of any subset of flow prefixes <= sender availability.
                # Missing aggregated sends weaken this implication only.
                prefix=[]
                for t,x in sorted(items,key=lambda a:a[0]):
                    prefix.append(x)
                    b=buf.get((s,i,c,t))
                    if b is None or len(prefix)<2:continue
                    row=[(v,1) for v in prefix]+[(b,-1)]
                    for v,a in row:
                        key=v.getIndex()
                        self.incidence[key].append(len(self.rows))
                        self.watched[key]=v
                    self.rows.append(row)
                    if len(self.rows)>=160:break
                if len(self.rows)>=160:break
            for v in self.watched.values():
                self.model.catchVarEvent(v,CHANGE,self)
            self.stats['watched']=len(self.watched)
        except Exception as exc:
            self.stats.update(errors=self.stats['errors']+1,message=str(exc)[:120])
        self.stats['seconds']+=perf_counter()-t0

    def eventexec(self,event):
        if self.stats['inferences']>=500:return
        self.stats['events']+=1
        self.dirty.update(self.incidence[event.getVar().getIndex()])

    def eventexitsol(self):
        for v in self.watched.values():self.model.dropVarEvent(v,CHANGE,self)
        self.dirty.clear()

class Propagate(Prop):
    def propresprop(self,*args):return {'result':R.DIDNOTFIND}
    def propexec(self,proptiming):
        w=self.watcher
        if not w.dirty or self.stats['inferences']>=500:return {'result':R.DIDNOTRUN}
        return self.flush()

    @measured
    def flush(self):
        w=self.watcher
        changed=0
        effort=self.policy.decide(self.model,self.stats,len(w.dirty))
        if not effort:return {'result':R.DIDNOTRUN}
        for _ in range(min(4*effort,len(w.dirty))):
            if not w.dirty or self.stats['inferences']>=500:break
            row=w.rows[w.dirty.pop()]
            if any(not v.isActive() for v,a in row):continue
            # Re-read every bound even if the event originated during probing.
            rows=[(k,a,int(v.getLbLocal()>.5),int(v.getUbLocal()>.5)) for k,(v,a) in enumerate(row)]
            self.stats['inferences']+=1
            for k,value in self.run(rows,0):
                if not valid_bound(rows,0,k,value):raise ValueError('Rejected invalid inference')
                v=row[k][0]
                infeasible,ok=self.model.tightenVarLb(v,1.) if value else self.model.tightenVarUb(v,0.)
                if infeasible:return {'result':R.CUTOFF}
                changed+=int(ok)
                self.stats['actions']+=int(ok)
        return {'result':R.REDUCEDDOM if changed else R.DIDNOTFIND}

def crossing(arcs,labels,s,d,D):
    # Time prefixes are closed under predecessors on every waiting chain.
    if type(labels)!=dict or any(type(k)!=int or type(t)!=int for k,t in labels.items()):
        raise ValueError('Non-integral partition')
    times={k:max(-1,min(t,D)) for k,t in labels.items()}
    times.update({s:-1,d:D})
    return [v for i,j,t,a,v in arcs if t>times.get(i,-1) and a<=times.get(j,-1)]

class Separate(Sepa):
    @measured
    def sepaexeclp(self):
        m=self.model
        if self.ctx.switch or self.stats['enabled']>=5 or self.stats['actions']>=24:return {'result':R.DIDNOTRUN}
        effort=self.policy.decide(m,self.stats,m.getNLPBranchCands())
        if not effort:return {'result':R.DIDNOTRUN}
        if not hasattr(self,'groups'):
            self.groups=defaultdict(list)
            self.buffers=[]
            self.seen=set()
            for v in m.getVars(transformed=False):
                info=identity(v)
                if not info:continue
                kind,idx=info
                if kind=='buffer':self.buffers.append((*idx,v))
                if kind=='flow':
                    s,i,j,c,t=idx
                    self.groups[s,c].append((i,j,t,t+self.ctx.arcs[i][j][0],v))
        added=tried=0
        cache={}
        for s,d,c,D,b in self.buffers:
            y=m.getSolVal(None,b)
            if y<1e-5:continue
            arcs=self.groups[s,c]
            if (s,c) not in cache:
                cache[s,c]=[(i,j,t,a,x) for i,j,t,a,v in arcs if (x:=m.getSolVal(None,v))>1e-7]
            support=cache[s,c]
            if not any(i==s and j==d and a<=D and x>=y-1e-6 for i,j,t,a,x in support):
                incoming=[i for i,j,t,a,x in support if j==d and a<=D]
                if len(incoming)<2:continue
                rows=[(i,j,t,a,x,s,d,D) for i,j,t,a,x in support if a<=D]
                self.stats['inferences']+=1
                tried+=1
                proposals=self.run(rows)
                if type(proposals)==dict:proposals=[proposals]
                if type(proposals)!=list or len(proposals)>3:raise ValueError('Invalid cut proposal')
                for labels in proposals:
                    cut=crossing(arcs,labels,s,d,D)
                    key=(b.name,tuple(v.name for v in cut))
                    if key not in self.seen and sum(m.getSolVal(None,v) for v in cut)<y-1e-5:
                        self.seen.add(key)
                        row=m.createEmptyRowSepa(self,'temporal_boundary',lhs=None,rhs=0.,local=False,removable=True)
                        try:
                            m.cacheRowExtensions(row)
                            m.addVarToRow(row,m.getTransformedVar(b),1.)
                            for v in cut:m.addVarToRow(row,m.getTransformedVar(v),-1.)
                            m.flushRowExtensions(row)
                            if m.isCutEfficacious(row):
                                cutoff=m.addCut(row)
                                self.stats['actions']+=1
                                added+=1
                                if cutoff:return {'result':R.CUTOFF}
                        finally:m.releaseRow(row)
                    if added>=effort or self.stats['actions']>=24:break
                if tried>=4*effort or added>=effort or self.stats['actions']>=24:break
        return {'result':R.SEPARATED if added else R.DIDNOTFIND}

class Congestion(Branchrule):
    def branchexecext(self,allowaddcons):return {'result':R.DIDNOTRUN}
    def branchexecps(self,allowaddcons):return {'result':R.DIDNOTRUN}
    @measured
    def branchexeclp(self,allowaddcons):
        m=self.model
        vs,vals,fracs,n,p,_=m.getLPBranchCands()
        if not self.policy.decide(m,self.stats,min(n,p)):return {'result':R.DIDNOTRUN}
        load=defaultdict(float)
        edges=[]
        for k in range(min(n,p)):
            info=identity(vs[k])
            if not info or info[0]!='flow':continue
            s,i,j,c,t=info[1]
            load[i,j,t]+=vals[k]
            edges.append((k,i,j,t))
        if not edges:return {'result':R.DIDNOTRUN}
        rows=[]
        for k,i,j,t in edges[:512]:
            delay,cap,_=self.ctx.arcs[i][j]
            rows.append((k,i,j,t,delay,cap,load[i,j,t],min(fracs[k],1.-fracs[k]),
                         m.getVarPseudocostScore(vs[k],vals[k]),self.ctx.h-t-delay))
        self.stats['inferences']+=1
        k=self.run(rows)
        if type(k)!=int or k not in {x[0] for x in rows}:raise ValueError('Rejected ineligible branch')
        m.branchVar(vs[k])
        self.stats['actions']+=1
        return {'result':R.BRANCHED}

def install(m,p,meta,programs,active):
    stats={}
    ctx=Context(meta,p)
    gate=compile_algorithm('decision',programs['trigger']) if programs.get('trigger') else None
    for name in active:
        obj={'prop':Propagate,'sepa':Separate,'branch':Congestion}[name]()
        obj.ctx=ctx
        obj.stats=stats[name]=dict(calls=0,inferences=0,events=0,actions=0,errors=0,rejected=0,seconds=0.)
        obj.policy=Policy(ctx,name,gate)
        obj.stats.update(opportunities=0,enabled=0,skipped=0,tree_enabled=0,tree_skipped=0,trace=[])
        obj.run=compile_algorithm('partition' if name=='sepa' else name,programs[name])
        args=(obj,'evo_'+name,'TE-CCL evolution')
        if name=='prop':
            w=Watch()
            w.ctx=ctx
            w.stats=obj.stats
            w.dirty=set()
            obj.watcher=w
            m.includeEventhdlr(w,'bound_watch','inventory bound events')
            m.includeProp(*args,presolpriority=0,presolmaxrounds=0,proptiming=SCIP_PROPTIMING.BEFORELP,
                          priority=10000000,freq=1,delay=False)
        elif name=='sepa':m.includeSepa(*args,priority=10000000,freq=1)
        else:m.includeBranchrule(*args,priority=10000000,maxdepth=10,maxbounddist=1.)
    return stats
