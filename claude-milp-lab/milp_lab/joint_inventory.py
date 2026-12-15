"""MILP design adapter for homogeneous chunks of pure GPU AllGather."""
from evolution_kernel import compile_algorithm
from functools import lru_cache
from collections import defaultdict
from pyscipopt import Model,quicksum
from teccl_plugins import Context,arrivals

def build(meta,p,programs):
    ip=p.get('InstanceParams',{})
    assert meta['objective_type']==3 and not ip.get('symmetry') and not p.get('use_one_less_epoch')
    ctx=Context(meta,p)
    if ctx.switch:raise ValueError('GPU-only joint formulation')
    ops={k:compile_algorithm('partition',programs[k]) for k in ('project','form','pack','strength','symmetry')}
    @lru_cache(None)
    def call(name,rows):
        return ops[name](list(rows)) if rows else ({} if name in ('pack','symmetry') else [])
    count=dict(project=0,form=0,pack=0,strength=0,symmetry=0)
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
    first_hops=defaultdict(list)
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
                        if i!=s:outgoing[s,i,c,t].append((j,x))
                        else:first_hops[s,c].append((j,t+lag,x))
            for t in range(w-1,h):
                row=quota[t] if w==1 else [v for u in range(t-w+1,t+1) for v in quota[u]]
                if len(row)>w*cap:m.addCons(quicksum(row)<=w*cap)
    obj=[]
    restore={}
    indeg=[sum(i in ctx.arcs[j] for j in nodes) for i in nodes]
    for s in gpu:
        weights=call('symmetry',tuple((i,distances[s][i],indeg[i],ctx.degree[i],h,
                       sum(e[1] for e in ctx.arcs[i].values())) for i in gpu if i!=s))
        if not isinstance(weights,dict) or any(type(v)!=int or not 0<=v<=1000 for v in weights.values()):
            raise ValueError('Invalid ordering key')
        keys=[[] for c in chunks]
        for i in gpu:
            if i==s:continue
            first=max(1,distances[s][i])
            periods=range(first,h)
            inc=[len(inflow[s,i,0,t]) for t in range(h+1)]
            out=[len(outgoing[s,i,0,t]) for t in range(h+1)]
            proj=set(call('project',tuple((t,inc[t],out[t],first,h,ctx.degree[i]) for t in periods)))
            comp=set(call('form',tuple((t,sum(inc[:t+1]),sum(inc[t+1:]),out[t],h) for t in periods)))
            hops=[a+distances[j][i] for j,a,x in first_hops[s,0]]
            cuts=set(call('strength',tuple((t,first,h,ctx.degree[i],inc[t],sum(a<=t for a in hops)) for t in periods))[:2])
            packs={j:call('pack',tuple((t,lag,cap,h,first) for t in range(first,h-lag+1)))
                   for j,(lag,cap,w) in ctx.arcs[i].items()}
            for c in chunks:
                arrivals_by_time=[(a,x) for a in range(1,h+1) for x in inflow[s,i,c,a]]
                m.addCons(quicksum(x for a,x in arrivals_by_time)==1)
                if weights.get(i,0):keys[c].extend(weights[i]*a*x for a,x in arrivals_by_time)
                sent=defaultdict(list)
                last=0
                for t in periods:
                    name=f'buffer_{s}_{i}_{c}_{t}'
                    if t in proj:
                        count['project']+=1
                        if t in comp:
                            b=1-quicksum(x for a,x in arrivals_by_time if a>t)
                            count['form']+=1
                        else:b=quicksum(x for a,x in arrivals_by_time if a<=t)
                        restore[name]=[x.name for a,x in arrivals_by_time if a<=t]
                    else:
                        b=m.addVar(name,vtype='B')
                        m.addCons(b==last+quicksum(inflow[s,i,c,t]))
                    obj.append(b)
                    last=b
                    for j,x in outgoing[s,i,c,t]:
                        start=packs[j].get(t,t)
                        if type(start)!=int or start>t:start=t
                        terms=[v for u,v in sent[j] if u>=start]
                        count['pack']+=bool(terms)
                        m.addCons(x+quicksum(terms)<=b)
                        sent[j].append((t,x))
                    if t in cuts:
                        m.addCons(b<=quicksum(x for j,a,x in first_hops[s,c] if a+distances[j][i]<=t))
                        count['strength']+=1
        for c in range(1,ctx.chunks):
            if keys[c]:
                m.addCons(quicksum(keys[c-1])<=quicksum(keys[c]))
                count['symmetry']+=1
    m.setObjective(-100*(quicksum(obj)+len(gpu)*(len(gpu)-1)*ctx.chunks))
    def lift(values):
        full=dict.fromkeys(zeros,0.)
        full.update(values)
        for name,xs in restore.items():full[name]=sum(values[x] for x in xs)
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
    return m,lift,len(zeros),count
