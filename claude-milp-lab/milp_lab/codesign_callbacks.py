"""V7 plugins. Reuse bound events, cut and branch adapters from V6."""
from pyscipopt import Presol,SCIP_HEURTIMING
from teccl_plugins import Schedule,arrivals,identity,measured
from adaptive_callbacks import install as adaptive, Context,R,compile_algorithm

class AvoidReturn(Presol):
    @measured
    def presolexec(self,nrounds,presoltiming):
        if self.done:return {'result':R.DIDNOTRUN}
        self.done=True
        ctx=self.ctx
        # In a positive-delay graph the ancestry of i must avoid j if i sends to j.
        dist={}
        for j in ctx.gpu:
            arcs={u:{v:e for v,e in edges.items() if v!=j} for u,edges in ctx.arcs.items()}
            for s in ctx.gpu:
                if s!=j:dist[s,j]=arrivals(arcs,s,ctx.n,ctx.h)
        vs=[]
        rows=[]
        for v in self.model.getVars(transformed=True):
            if not v.isActive() or v.getUbGlobal()<.5:continue
            info=identity(v)
            if not info or info[0]!='flow':continue
            s,i,j,c,t=info[1]
            if i==s or s==j or t>=dist[s,j][i]:continue
            lag,cap,w=ctx.arcs[i][j]
            rows.append((len(vs),t,dist[s,j][i],lag,ctx.h,cap))
            vs.append(v)
        self.stats['candidates']=len(vs)
        fixed=0
        for a in range(0,len(rows),256):
            self.stats['inferences']+=1
            ids=self.run(rows[a:a+256])
            if not isinstance(ids,list) or any(type(x)!=int or not a<=x<min(len(vs),a+256) for x in ids):
                raise ValueError('Not certified')
            for x in dict.fromkeys(ids):
                infeas,ok=self.model.fixVar(vs[x],0.)
                if infeas:return {'result':R.CUTOFF,'nnewfixedvars':fixed}
                fixed+=int(ok)
                self.stats['actions']+=int(ok)
        return {'result':R.SUCCESS if fixed else R.DIDNOTFIND,'nnewfixedvars':fixed}

def install(m,p,meta,programs,active):
    ctx=Context(meta,p)
    if ctx.switch:raise ValueError('Unsupported switch')
    stats=adaptive(m,p,meta,programs,[k for k in active if k not in ('presol','heur')])
    for k in ('presol','heur'):
        if k not in active:continue
        obj=AvoidReturn() if k=='presol' else Schedule()
        obj.ctx=ctx
        obj.done=False
        obj.stats=stats[k]=dict(calls=0,inferences=0,events=0,actions=0,errors=0,rejected=0,seconds=0.,
                              opportunities=0,enabled=0,skipped=0,tree_enabled=0,tree_skipped=0,trace=[])
        obj.run=compile_algorithm('partition',programs[k])
        if k=='presol':m.includePresol(obj,'avoid_return','ancestry proof',priority=10000000,maxrounds=1)
        else:
            obj.actions={'relay'}
            def score(early,degree,fanout,remaining,delay,capacity):
                stats['heur']['inferences']+=1
                return obj.run([(early,degree,fanout,remaining,delay,capacity)])
            obj.score=score
            m.includeHeur(obj,'v7_schedule','constructive relay',dispchar='T',priority=1000000,
                          freq=0,timingmask=SCIP_HEURTIMING.BEFORENODE)
    return stats
