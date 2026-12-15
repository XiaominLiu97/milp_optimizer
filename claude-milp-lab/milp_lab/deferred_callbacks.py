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
