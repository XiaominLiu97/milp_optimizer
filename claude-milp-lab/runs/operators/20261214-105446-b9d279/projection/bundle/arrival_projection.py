"""Flow-only projection of GPU AllGather, PAPER objective, no switches."""
from collections import defaultdict
from pyscipopt import Model, quicksum
from teccl_plugins import Context, arrivals

def supported(meta,p):
    ip=p.get('InstanceParams',{})
    return (not meta['switch_indices'] and meta['nodes']>1 and meta['objective_type']==3
            and not ip.get('symmetry') and not p.get('use_one_less_epoch')
            and all(row[i]<=0 for i,row in enumerate(meta['capacity'])))


def build(meta,p,programs):
    if not supported(meta,p):raise ValueError('Outside projection domain')
    ctx=Context(meta,p)
    h=ctx.h
    m=Model('TECCL_arrival')
    incoming=defaultdict(list)
    quotas=defaultdict(list)
    outgoing=defaultdict(list)
    fixed=[]
    chunks=range(ctx.chunks)
    # Only omit flows with a proof. Late flows already do not exist in the source model.
    for s in ctx.gpu:
        dist=arrivals(ctx.arcs,s,ctx.n,h)
        for i in ctx.gpu:
            for j,(lag,cap,w) in ctx.arcs[i].items():
                if j==s:continue
                for c in chunks:
                    for t in range(h-lag+1):
                        name=f'flow_{s}_{i}_{j}_{c}_{t}'
                        if t<dist[i] and 'flow' in programs['presol']['actions']:
                            fixed.append(name)
                            continue
                        x=m.addVar(name,vtype='B',obj=-100*(h-t-lag+1))
                        incoming[s,j,c].append((t+lag,x))
                        quotas[i,j,t].append(x)
                        if s!=i:outgoing[s,i,j,c].append((t,x))
    for s in ctx.gpu:
        for j in ctx.gpu:
            if j==s:continue
            for c in chunks:
                m.addCons(quicksum(x for _,x in incoming[s,j,c])==1)
    # For a fixed directed link, a commodity can be received at most once.
    # Prefix dominance implies each original flow <= available sender buffer.
    for (s,i,j,c),xs in outgoing.items():
        prefix=[]
        for t,x in xs:
            prefix.append(x)
            m.addCons(quicksum(prefix)<=quicksum(y for a,y in incoming[s,i,c] if a<=t))
    for i in ctx.gpu:
        for j,(_,cap,w) in ctx.arcs[i].items():
            for t in range(w-1,h):
                terms=[x for u in range(t-w+1,t+1) for x in quotas[i,j,u]]
                if terms:m.addCons(quicksum(terms)<=w*cap)
    m.setMinimize()

    def lift(values):
        full=dict.fromkeys(fixed,0.)
        full.update(values)
        for s in ctx.gpu:
            for j in ctx.gpu:
                for c in chunks:
                    seen=float(j==s)
                    delivered=defaultdict(float)
                    for a,x in incoming[s,j,c]:delivered[a]+=values[x.name]
                    for t in range(h):
                        full[f'buffer_{s}_{j}_{c}_{t}']=seen
                        seen+=delivered[t+1]
                        if j!=s:full[f'total_demand_{s}_{j}_{c}_{t}']=seen
        return full
    return m,lift,len(fixed)
