"""The only bridge from generated kernels to SCIP. All proposed inferences checked here."""
from collections import defaultdict
from time import perf_counter
from pyscipopt import (Eventhdlr,Prop,Sepa,Branchrule,SCIP_RESULT as R, SCIP_PROPTIMING,SCIP_EVENTTYPE as EVT)
from teccl_plugins import Context,identity,measured
from evolution_kernel import compile_algorithm,valid_cut,valid_bound

CHANGE=EVT.LBTIGHTENED|EVT.UBTIGHTENED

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
                    if len(self.rows)>=512:break
                if len(self.rows)>=512:break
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
        for _ in range(min(32,len(w.dirty))):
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

class Separate(Sepa):
    @measured
    def sepaexeclp(self):
        m=self.model
        if self.stats['calls']>3:return {'result':R.DIDNOTRUN}
        if not hasattr(self,'groups'):
            self.groups=defaultdict(dict)
            self.buffers={}
            self.seen=set()
            ctx=self.ctx
            for v in m.getVars(transformed=False):
                info=identity(v)
                if not info:continue
                kind,idx=info
                if kind=='buffer':self.buffers[idx]=v
                if kind!='flow':continue
                s,i,j,c,t=idx
                if s==i or {s,i,j}&ctx.switch:continue
                if t+ctx.arcs[i][j][0]<=ctx.h:self.groups[s,i,j,c][t]=v
        added=0
        for key,xs in self.groups.items():
            if len(xs)<2:continue
            s,i,j,c=key
            vals=[(t,m.getSolVal(None,xs[t])) for t in sorted(xs)]
            if sum(x>1e-6 for t,x in vals)<2:continue
            bs={t:self.buffers[s,i,c,t] for t in xs}
            rows=[(t,x,m.getSolVal(None,bs[t])) for t,x in vals]
            self.stats['inferences']+=1
            terms,rhs=self.run(rows)
            if not valid_cut(rows,(terms,rhs)):
                self.stats['rejected']+=1
                continue
            if not terms:continue
            fingerprint=(key,tuple(tuple(y) for y in terms),rhs)
            if fingerprint in self.seen:continue
            activity=sum(a*m.getSolVal(None,xs[t])+b*m.getSolVal(None,bs[t]) for t,a,b in terms)
            if activity<=rhs+1e-5:continue
            self.seen.add(fingerprint)
            row=m.createEmptyRowSepa(self,'synth',lhs=None,rhs=float(rhs),local=False,removable=True)
            try:
                m.cacheRowExtensions(row)
                for t,a,b in terms:
                    if a:m.addVarToRow(row,m.getTransformedVar(xs[t]),float(a))
                    if b:m.addVarToRow(row,m.getTransformedVar(bs[t]),float(b))
                m.flushRowExtensions(row)
                if m.isCutEfficacious(row):
                    cutoff=m.addCut(row)
                    self.stats['actions']+=1
                    added+=1
                    if cutoff:return {'result':R.CUTOFF}
            finally:m.releaseRow(row)
            if added>=10:break
        return {'result':R.SEPARATED if added else R.DIDNOTFIND}

class Congestion(Branchrule):
    def branchexecext(self,allowaddcons):return {'result':R.DIDNOTRUN}
    def branchexecps(self,allowaddcons):return {'result':R.DIDNOTRUN}
    @measured
    def branchexeclp(self,allowaddcons):
        m=self.model
        vs,vals,fracs,n,p,_=m.getLPBranchCands()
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
    for name in active:
        obj={'prop':Propagate,'sepa':Separate,'branch':Congestion}[name]()
        obj.ctx=ctx
        obj.stats=stats[name]=dict(calls=0,inferences=0,events=0,actions=0,errors=0,rejected=0,seconds=0.)
        obj.run=compile_algorithm(name,programs[name])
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
        elif name=='sepa':m.includeSepa(*args,priority=10000000,freq=0)
        else:m.includeBranchrule(*args,priority=10000000,maxdepth=10,maxbounddist=1.)
    return stats
