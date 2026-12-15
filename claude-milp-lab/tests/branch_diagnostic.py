"""Isolated callback coverage, never a performance benchmark."""
import sys
from pathlib import Path
from pyscipopt import SCIP_PARAMSETTING
from milp_lab.operator_study import instance, accelerator, read_json,write_json
from milp_lab.worker import load_module

def probe(run):
    engine=accelerator(run/'bundle')
    plugin=load_module(run/'bundle/teccl_plugins.py')
    programs=read_json(run/'programs.json')['programs']
    for size,chunks,epochs,bw,lat in [(3,1,10,.94,191),(3,1,8,.97,88)]:
        p=instance('diagnostic','Mesh',size=size,chunks=chunks,epochs=epochs,bandwidth=bw,latency=lat)['params']
        trials=[]
        for on in (True,False):
            m=engine.module.build_model(p)
            m.hideOutput()
            m.setParam('limits/time',5.)
            m.setParam('misc/usesymmetry',0)
            m.setPresolve(SCIP_PARAMSETTING.OFF)
            m.setSeparating(SCIP_PARAMSETTING.OFF)
            m.setHeuristics(SCIP_PARAMSETTING.OFF)
            stats=plugin.install(m,p,engine.module.describe(p),programs,['branch'] if on else [])
            m.optimize()
            r=dict(status=str(m.getStatus()),stats=stats,nodes=m.getNNodes(),
                   objective=m.getObjVal() if m.getNSols() else None)
            print(size,chunks,epochs,r,flush=True)
            trials.append(r)
            m.freeProb()
            if on and (not stats['branch']['actions'] or r['status']!='optimal'):break
        if len(trials)==2 and trials[1]['status']=='optimal':
            assert not trials[0]['stats']['branch']['errors']
            assert abs(trials[0]['objective']-trials[1]['objective'])<1e-5
            write_json(run/'branch-diagnostic.json',dict(params=p,disabled=['symmetry','presolve','separation','heuristics'],
                operator=trials[0],control=trials[1],purpose='callback coverage only'))
            return
    raise ValueError('No completed paired branching case')

if __name__=='__main__':probe(Path(sys.argv[1]))
