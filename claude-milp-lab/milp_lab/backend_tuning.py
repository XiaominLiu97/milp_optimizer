"""Deterministic data splits and quality-aware scoring for exact SCIP tuning."""
import itertools
import math
import random
import statistics


def instance(identifier, topology, *, size=1, chunks=1, epochs=10, bandwidth=1., latency=20, duration=None):
    return {'id':identifier, 'params':{
        'TopologyParams':{'name':topology,'chassis':size if topology in ('NDv2','DGX2') else 1,
                          'side_length':size if topology=='Mesh' else 3,'chunk_size':.0625,
                          'bandwidth_scale':bandwidth,'latency_us':latency},
        'InstanceParams':{'num_chunks':chunks,'num_epochs':epochs,'objective_type':3,'solution_method':1,
                          'epoch_type':3,'epoch_duration':duration or {'Mesh':.001,'DGX1':.0025,'NDv2':.005,'DGX2':.005}[topology]}}}


def make_plan():
    train=[]
    # Configurations are fixed before any timings. Large cases retain timeouts.
    specs=[(1,8,.75,20),(1,10,1.,200),(1,12,1.5,600),(2,10,1.,20),
           (2,12,1.5,200),(1,14,.8,400),(1,10,1.2,50),(2,14,2.,600)]
    for top in ('Mesh','DGX1'):
        for i,(chunks,h,bw,lat) in enumerate(specs):
            train.append(instance(f'train-{top.lower()}-{i}',top,size=(4 if i in (5,6) else 3) if top=='Mesh' else 1,
                                  chunks=chunks,epochs=h,bandwidth=bw,latency=lat))
    validation=[instance(f'validation-ndv2-{i}','NDv2',size=size,chunks=chunks,epochs=h,bandwidth=bw,latency=lat)
                for i,(size,chunks,h,bw,lat) in enumerate([(1,1,10,.8,200),(2,1,11,1.,20),(2,1,12,1.25,800),(1,2,12,1.5,600)])]
    topology_test=[instance(f'test-dgx2-{i}','DGX2',size=size,chunks=chunks,epochs=h,bandwidth=bw,latency=lat)
                   for i,(size,chunks,h,bw,lat) in enumerate([(2,1,10,.9,300),(2,1,10,1.1,200),(2,1,12,1.35,700),(2,2,12,1.6,1100)])]
    configuration_test=[instance('config-mesh-small','Mesh',size=2,chunks=2,epochs=11,bandwidth=.9,latency=350),
                        instance('config-mesh-large','Mesh',size=4,epochs=13,bandwidth=1.35,latency=300),
                        instance('config-dgx1-chunks','DGX1',chunks=2,epochs=11,bandwidth=1.3,latency=350),
                        instance('config-dgx1-latency','DGX1',epochs=13,bandwidth=.9,latency=900)]
    profiles={
        'default':{}, 'rins_5':{'heuristics/rins/freq':5}, 'rins_off':{'heuristics/rins/freq':-1},
        'pump_off':{'heuristics/feaspump/freq':-1}, 'pump_5':{'heuristics/feaspump/freq':5},
        'presolve_5':{'presolving/maxrounds':5}, 'presolve_10':{'presolving/maxrounds':10},
        'presolve_0':{'presolving/maxrounds':0},
        'rootcuts_0':{'separating/maxroundsroot':0}, 'rootcuts_10':{'separating/maxroundsroot':10},
        'rootcuts_30':{'separating/maxroundsroot':30}, 'treecuts_0':{'separating/maxrounds':0},
        'cuts_lean':{'separating/maxroundsroot':10,'separating/maxrounds':1},
        'pscost':{'branching/pscost/priority':100000},
        'reliable_1':{'branching/relpscost/maxreliable':1.},
        'reliable_10':{'branching/relpscost/maxreliable':10.},
        'score_sum':{'branching/scorefunc':'s'}, 'prefer_binary':{'branching/preferbinary':True},
        'lp_dual':{'lp/initalgorithm':'d','lp/resolvealgorithm':'d'},
        'lp_primal':{'lp/initalgorithm':'p','lp/resolvealgorithm':'p'},
        'symmetry_off':{'misc/usesymmetry':0}, 'conflict_off':{'conflict/enable':False},
        'lean_search':{'separating/maxroundsroot':10,'heuristics/feaspump/freq':-1,'heuristics/rins/freq':5},
        'primal_search':{'heuristics/feaspump/freq':5,'heuristics/rins/freq':5,'branching/preferbinary':True},
    }
    return {'version':1,'training':train,'validation':validation,'configuration_test':configuration_test,
            'topology_test':topology_test,'topology_groups':{'train':['Mesh','DGX1'],'validation':['NDv2'],'test':['DGX2']},
            'profiles':profiles,'screen_ids':[train[i]['id'] for i in (0,3,5,6,8,11,13,14)],
            'screen_seed':0,'screen_limit':6,'finalist_count':3,'refine_seeds':[1,2,3], 'refine_limit':12,
            'evaluation_seeds':[11,23,37,51,71],'evaluation_limit':20,
            'gate':{'minimum_speedup':1.10,'minimum_case_win_fraction':.6,'maximum_case_slowdown':1.5,'bootstrap_lower':1.0},
            'warm_start':'off','gap':0,'threads':1,'test_bank_read_only':True,
            'scope':'PAPER objective, explicit horizon. Topology families held out within this run; all constructors existed in prior development.',
            'selection_rule':'Screen 24 fixed profiles, then at most 6 compatible pair combinations of the best 4 non-default profiles; refine top 3 on all training cases; select exactly one before validation; no retries against validation or test.',
            'deployment_rule':'One global profile only if training and validation gates pass; otherwise defaults. Always report locked challenger on test, separately from deployment.'}


def proven(row):
    return row['status']=='infeasible' or (row['status']=='optimal' and row['feasible'] and not row['verification_errors'])


def same_quality(a,b):
    if a['status']==b['status']=='infeasible':return True
    return (a['status']==b['status']=='optimal' and proven(a) and proven(b)
            and abs(a['objective']-b['objective'])<=1e-5)


def score(rows,limit):
    # PAR-2 charges unresolved jobs twice the SCIP budget plus their preparation.
    # This is a selection score, never called a completed-solve speedup.
    costs=[r['pipeline_seconds'] if proven(r) else 2*limit+r['preparation_seconds'] for r in rows]
    return math.exp(statistics.mean(math.log(1+x) for x in costs))-1


def compare(base,candidate,gate=None):
    bm={(r['instance_id'],r['seed']):r for r in base};cm={(r['instance_id'],r['seed']):r for r in candidate}
    if bm.keys()!=cm.keys() or not bm:raise ValueError('Unpaired or empty comparison')
    groups={};unresolved=[];mismatch=[]
    for key,b in bm.items():
        c=cm[key]
        if same_quality(b,c):groups.setdefault(key[0],[]).append((b,c))
        elif proven(b) and proven(c):mismatch.append(key)
        else:unresolved.append(key)
    cases=[]
    for name in sorted({k[0] for k in bm}):
        pairs=groups.get(name,[]);complete=len(pairs)==sum(k[0]==name for k in bm)
        med=lambda field,index:statistics.median(p[index][field] for p in pairs) if pairs else None
        b,c=med('pipeline_seconds',0),med('pipeline_seconds',1)
        cases.append({'id':name,'all_pairs_proven_equal':complete,'paired_count':len(pairs),
                      'baseline_seconds':b,'candidate_seconds':c,'speedup':b/c if complete else None,
                      'baseline_scip':med('solve_seconds',0),'candidate_scip':med('solve_seconds',1)})
    speeds=[c['speedup'] for c in cases if c['speedup'] is not None]
    geo=math.exp(statistics.mean(map(math.log,speeds))) if speeds else None
    # Resample entire cases, preserving correlations between their seeds.
    ci=None
    if len(speeds)>1:
        rng=random.Random(8291);logs=list(map(math.log,speeds))
        samples=sorted(math.exp(statistics.mean(rng.choices(logs,k=len(logs)))) for _ in range(2000))
        ci=[samples[49],samples[1949]]
    wins=sum(s>1 for s in speeds)/len(cases)
    stable=bool(gate and not unresolved and not mismatch and len(speeds)==len(cases)
                and geo>=gate['minimum_speedup'] and wins>=gate['minimum_case_win_fraction']
                and min(speeds)>=1/gate['maximum_case_slowdown'] and ci and ci[0]>gate['bootstrap_lower'])
    return {'cases':cases,'geomean_completed_case_speedup':geo,'case_bootstrap_95_interval':ci,
            'case_win_fraction':wins,'unresolved_pairs':unresolved,'quality_mismatches':mismatch,
            'all_pairs_proven_equal':not unresolved and not mismatch,'accepted':stable}


def combinations(ranked,profiles):
    result={}
    seen={tuple(sorted(p.items())) for p in profiles.values()}
    for left,right in itertools.combinations([n for n in ranked if n!='default'][:4],2):
        a,b=profiles[left],profiles[right]
        if any(k in b and b[k]!=v for k,v in a.items()):continue
        merged={**a,**b};signature=tuple(sorted(merged.items()))
        if signature not in seen:result[f'joint_{left}_{right}']=merged;seen.add(signature)
    return result
