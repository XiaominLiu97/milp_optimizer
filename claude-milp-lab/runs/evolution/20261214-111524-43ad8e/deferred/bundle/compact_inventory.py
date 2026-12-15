"""Exact one-shot PAPER variant. Retain sparse buffer recurrences, project out demand."""
from collections import defaultdict
from pyscipopt import Model,quicksum
from teccl_plugins import Context,arrivals

def build(meta,p):
    ip=p.get('InstanceParams',{})
    assert meta['objective_type']==3 and not ip.get('symmetry') and not p.get('use_one_less_epoch')
    ctx=Context(meta,p)
    h=ctx.h
    gpu=ctx.gpu
    assert len(gpu)>1 and not any(row[i]>0 for i,row in enumerate(meta['capacity']))
    m=Model('compact_inventory')
    m.hideOutput()
    chunks=range(ctx.chunks)
    nodes=range(ctx.n)
    zeros=[]
    inflow=defaultdict(list)
    outgoing=defaultdict(list)
    distances={s:arrivals(ctx.arcs,s,ctx.n,h) for s in gpu}
    for i in nodes:
        for j,(lag,cap,w) in ctx.arcs[i].items():
            stop=h if i in ctx.switch else h-lag+1-int(j in ctx.switch and not ip.get('switch_to_gpu_link_on',False))
            quota=[[] for _ in range(h)]
            for s in nodes:
                if s==j:continue
                first=distances[s][i] if s in distances else h+1
                for c in chunks:
                    prefix=f'flow_{s}_{i}_{j}_{c}_'
                    for t in range(stop):
                        if t<first:
                            zeros.append(prefix+str(t))
                            continue
                        x=m.addVar(prefix+str(t),vtype='B')
                        quota[t].append(x)
                        inflow[s,j,c,t+lag].append(x)
                        if i!=s:outgoing[s,i,c,t].append(x)
            for t in range(w-1,h):
                row=quota[t] if w==1 else [v for u in range(t-w+1,t+1) for v in quota[u]]
                if len(row)>w*cap:m.addCons(quicksum(row)<=w*cap)
    # B(t) is sufficient state. For PAPER, d(t)=B(t+1); d(H-1)=1.
    m.addObjoffset(-100*len(gpu)*(len(gpu)-1)*ctx.chunks)
    for s in gpu:
        for i in nodes:
            if i==s:continue
            first=max(1,distances[s][i])
            for c in chunks:
                if i in ctx.switch:
                    for t in range(first,h):
                        xs=outgoing.get((s,i,c,t))
                        if not xs:continue
                        incoming=quicksum(inflow[s,i,c,t])
                        if ip.get('switch_copy',True):
                            for x in xs:m.addCons(x<=incoming)
                        else:m.addCons(quicksum(xs)<=incoming)
                    continue
                last=0
                for t in range(first,h):
                    b=m.addVar(f'buffer_{s}_{i}_{c}_{t}',vtype='B',obj=-100)
                    m.addCons(b==last+quicksum(inflow[s,i,c,t]))
                    for x in outgoing.get((s,i,c,t),()):m.addCons(x<=b)
                    last=b
                m.addCons(quicksum(inflow[s,i,c,h])+last==1)
    def lift(values):
        full=dict.fromkeys(zeros,0.)
        full.update(values)
        for s in nodes:
            for i in nodes:
                demanded=s!=i and i not in ctx.switch and s not in ctx.switch
                source=float(i==s and i not in ctx.switch)
                for c in chunks:
                    prefix=f'buffer_{s}_{i}_{c}_'
                    for t in range(h):
                        v=full.setdefault(prefix+str(t),source)
                        if demanded and t:full[f'total_demand_{s}_{i}_{c}_{t-1}']=v
                    if demanded:full[f'total_demand_{s}_{i}_{c}_{h-1}']=1.
        return full
    return m,lift,len(zeros)

"""Defer compilation and network indexing until SCIP actually requests the plugin."""
from time import perf_counter
from pyscipopt import Sepa,Branchrule,SCIP_RESULT as R
from runtime_worker import load_module

def install_deferred(m,p,meta,programs,root):
    stats={}
    adapters=[]
    def delegate(self,kind,method,*args):
        if self.fn is None:
            start=perf_counter()
            try:
                if not adapters:adapters.append(load_module(root/'evolution_callbacks.py'))
                api=adapters[0]
                self.ctx=api.Context(meta,p)
                self.run=api.compile_algorithm(kind,programs[kind])
                self.fn=getattr(api.Separate if kind=='sepa' else api.Congestion,method)
            except Exception as exc:
                self.stats['errors']+=1
                self.stats['message']=str(exc)[:140]
                return {'result':R.DIDNOTRUN}
            finally:self.stats['seconds']+=perf_counter()-start
        return self.fn(self,*args)
    class LazySepa(Sepa):
        def sepaexeclp(self):return delegate(self,'sepa','sepaexeclp')
    class LazyBranch(Branchrule):
        def branchexecext(self,allowaddcons):return {'result':R.DIDNOTRUN}
        def branchexecps(self,allowaddcons):return {'result':R.DIDNOTRUN}
        def branchexeclp(self,allowaddcons):return delegate(self,'branch','branchexeclp',allowaddcons)
    for key,cls in [('sepa',LazySepa),('branch',LazyBranch)]:
        plugin=cls()
        plugin.stats=stats[key]=dict(calls=0,inferences=0,events=0,actions=0,errors=0,rejected=0,seconds=0.)
        plugin.fn=None
        if key=='sepa':m.includeSepa(plugin,'on_demand_sep','Deferred separation',priority=10000000,freq=0)
        else:m.includeBranchrule(plugin,'on_demand_branch','Deferred bottleneck branching',priority=10000000,maxdepth=10,maxbounddist=1.)
    return stats
