"""Fixed before agent calls. All held-out rows are excluded from fitting."""
from itertools import product
import statistics

from .backend_tuning import instance, make_plan, same_quality, proven
from .scip_selector import fit_selector, choose_profile


def plan(extended=False):
    # Bracket both communication cost and epoch count in each local region.
    groups = [('Mesh',3,2,12,210,510), ('DGX1',1,2,12,340,830),
              ('NDv2',1,1,10,90,420)]
    if extended:
        groups += [('Mesh',4,1,12,12,90), ('DGX1',1,1,11,40,210),
                   ('NDv2',2,1,12,620,940), ('Mesh',3,1,10,12,95)]
    data = dict(training=[], validation=[], configuration_test=[], topology_test=[])
    for i,(top,n,c,h,lo,hi) in enumerate(groups):
        for label,offset,bw,lat,chunk in [('a',-1,1.03,lo,.0625), ('b',1,1.64,hi,.0625),
                                          ('v',0,1.21,(lo+hi)//2,.060),
                                          ('x',0,1.43,(2*lo+hi)//3,.068)]:
            split = {'a':'training','b':'training','v':'validation','x':'configuration_test'}[label]
            item = instance(f'{top}-{i}{label}',top,size=n,chunks=c,epochs=h+offset,bandwidth=bw,latency=lat)
            item['params']['TopologyParams']['chunk_size']=chunk
            data[split].append(item)
    data['configuration_test'].append(instance('Mesh-chunks3','Mesh',size=2,chunks=3,epochs=9,bandwidth=1.47,latency=72))
    data['topology_test'].append(instance('DGX2-novel','DGX2',size=2,epochs=8,bandwidth=1.22,latency=330))
    if extended:
        data['topology_test'] += [instance(f'DGX2-{i}','DGX2',size=2,chunks=c,epochs=h,bandwidth=bw,latency=lat)
                                  for i,(c,h,bw,lat) in enumerate([(1,10,1.27,770),(2,12,1.72,980)])]
    data.update(screen_seed=0,train_seeds=[1,2,3] if extended else [1,2],
                eval_seeds=[11,23,37,51,71] if extended else [11,23],
                screen_limit=6 if extended else 3,train_limit=12 if extended else 5,
                eval_limit=25 if extended else 10,finalists=4 if extended else 2,
                min_gain=1.05,max_slowdown=1.25,extended=extended)
    return data


def domains():
    allowed={}
    for values in make_plan()['profiles'].values():
        for k,v in values.items():
            if v not in allowed.setdefault(k,[]):allowed[k].append(v)
    root={k:v for k,v in allowed.items() if k.startswith(('presolving/','separating/','lp/'))}
    return {'root':root,'tree':{k:v for k,v in allowed.items() if k not in root},'combine':allowed}


def permitted(settings,allowed):
    return (isinstance(settings,dict) and 1<=len(settings)<=4 and
            all(any(type(v) is type(x) and v==x for x in allowed.get(k,[])) for k,v in settings.items()))


def actions(profiles):
    result={}
    for form,profile in product(('reference','candidate'),profiles):
        name=('ref+' if form=='reference' else 'milp+')+profile
        if profile=='default':name='reference' if form=='reference' else 'default'
        result[name]=dict(profile=name,formulation=form,settings=profiles[profile],callback=profile=='scores')
    return result


def failed_callback(r):
    return any(r['policy_stats'].get(k,0) for k in ('cut_fallback','branch_fallback','score_failures'))


def fit(rows,design,portfolio,version):
    if 'regions' in design:
        if len(rows)!=sum(len(g['training'])*len(g['train_seeds'])*len(g['portfolio']) for g in design['regions']):
            raise ValueError('Unexpected pooled training size')
        regions=[]
        for g in design['regions']:
            ids={item['id'] for item in g['training']}
            if any(portfolio[k]!=a for k,a in g['portfolio'].items()):
                raise ValueError('Conflicting action definitions')
            regions.append(fit([r for r in rows if r['instance_id'] in ids],g,g['portfolio'],version))
        return dict(version=2,enabled=True,solver_version=version,regions=regions)
    expected=set(product([i['id'] for i in design['training']],design['train_seeds'],portfolio))
    if len(rows)!=len(expected) or {(r['instance_id'],r['seed'],r['profile']) for r in rows}!=expected:
        raise ValueError('Incomplete or duplicated training matrix')
    selector=fit_selector(rows,design['training'],{k:a['settings'] for k,a in portfolio.items()})
    selector.update(solver_version=version,joint_actions=portfolio)
    # Compare every combination to compact/default. Never reward a silent callback.
    for e in selector['examples']:
        for name,action in portfolio.items():
            subset=[r for r in rows if r['instance_id']==e['id'] and r['profile']==name]
            if action['callback'] and any(failed_callback(r) or not
                    (r['policy_stats'].get('cut_success') or r['policy_stats'].get('branch_success')) for r in subset):
                e['evidence'][name]['valid']=False
    return selector


def evaluate(rows,selector,training=False):
    """In-sample routing reuses actual factorial rows. Holdouts use fresh calls."""
    groups={}
    for row in rows:
        groups.setdefault(row['instance_id'],{}).setdefault(row['seed'],{})[row['profile']]=row
    result=[]
    for identifier,seeds in groups.items():
        route=choose_profile(selector,next(iter(seeds.values()))['default']['features'])
        name=route['profile']
        backend='ref+'+name.split('+')[-1] if '+' in name else 'reference'
        chosen={key:[r[key] for r in seeds.values()] for key in ('reference','default')}
        chosen['joint']=[r[name if training else 'joint'] for r in seeds.values()]
        chosen['backend']=[r[backend if training else 'backend'] for r in seeds.values()]
        if not training:chosen['previous']=[r['previous'] for r in seeds.values()]
        if not training and any(r['selection']['profile']!=name for r in chosen['joint']):
            raise ValueError('Frozen route mismatch')
        def ratio(a,b):
            if all(same_quality(x,y) for x,y in zip(chosen[a],chosen[b])):
                return seconds[a]/seconds[b]
        seconds={k:statistics.median(r['pipeline_seconds'] for r in group) for k,group in chosen.items()}
        result.append(dict(id=identifier,route=name,reason=route['reason'],seconds=seconds,
            states={k:[r['status'] for r in group] for k,group in chosen.items()},
            total=ratio('reference','joint'),milp=ratio('reference','default'),
            backend=ratio('reference','backend'),increment=ratio('default','joint'),
            previous=None if training else ratio('previous','joint'),
            tuned=bool(route['settings'] or route.get('callback')),
            regressions=sum(proven(x) and not proven(y) for k in chosen if k in ('reference','default','previous')
                            for x,y in zip(chosen[k],chosen['joint']))))
    def geo(field):
        values=[r[field] for r in result if r[field] is not None]
        return {'count':len(values),'ratio':statistics.geometric_mean(values) if values else None}
    return {'cases':result,'tuned':sum(c['tuned'] for c in result),
            'ratios':{key:geo(key) for key in ('total','milp','backend','increment','previous')}}
