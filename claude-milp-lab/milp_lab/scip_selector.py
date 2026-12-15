"""Small, transparent offline portfolio selector; never calls SCIP.optimize()."""
import math
import statistics

CATEGORICAL=('switches','chunks','objective','switch_copy','switch_to_gpu_link_on','symmetry','one_less_epoch','alpha_threshold')
NUMERIC=('nodes','links','epochs','min_epoch_capacity','max_epoch_capacity','max_latency_epochs','min_degree','max_degree')


def scenario_features(meta,params):
    links=[(i,j,c) for i,row in enumerate(meta['capacity']) for j,c in enumerate(row) if c>0]
    inst=params.get('InstanceParams',{});dt=meta['epoch_duration']
    degrees=[sum(c>0 for c in row) for row in meta['capacity']]
    return {'nodes':meta['nodes'],'switches':len(meta['switch_indices']),'links':len(links),
        'chunks':inst.get('num_chunks',1),'epochs':meta['num_epochs'],
        'min_epoch_capacity':min(c*dt for _,_,c in links),'max_epoch_capacity':max(c*dt for _,_,c in links),
        'max_latency_epochs':max(meta['alpha'][i][j]/dt for i,j,_ in links),
        'min_degree':min(degrees),'max_degree':max(degrees),'objective':meta['objective_type'],
        'switch_copy':int(inst.get('switch_copy',True)),
        'switch_to_gpu_link_on':int(inst.get('switch_to_gpu_link_on',False)),
        'symmetry':int(inst.get('symmetry',False)),'one_less_epoch':int(params.get('use_one_less_epoch',False)),
        'alpha_threshold':inst.get('alpha_threshold',.1)}


def fit_selector(rows,instances,profiles):
    """Only the complete training matrix is accepted; no validation labels here."""
    if not rows or any(r['stage']!='refine' for r in rows):raise ValueError('Only refine training records are allowed')
    ids={c['id']:c for c in instances}
    if {r['instance_id'] for r in rows}!=set(ids):raise ValueError('Training instance mismatch')
    grouped={}
    for r in rows:
        if r['profile'] not in profiles:raise ValueError('Unknown training profile')
        key=(r['instance_id'],r['profile'],r['seed'])
        if key in grouped:raise ValueError('Duplicate training measurement')
        grouped[key]=r
    seeds=sorted({r['seed'] for r in rows});examples=[]
    for identifier,item in sorted(ids.items()):
        base=[grouped[(identifier,'default',s)] for s in seeds]
        feature=scenario_features(base[0]['effective_topology'],item['params']);evidence={}
        for name in profiles:
            ratios=[];valid=True
            for s,b in zip(seeds,base):
                c=grouped[(identifier,name,s)]
                valid=valid and b['status']==c['status']=='optimal' and b['feasible'] and c['feasible'] and not b['verification_errors'] and not c['verification_errors'] and abs(b['objective']-c['objective'])<=1e-5
                ratios.append(b['pipeline_seconds']/c['pipeline_seconds'])
            evidence[name]={'valid':valid,'minimum_seed_speedup':min(ratios),
                            'median_speedup':statistics.median(ratios)}
        examples.append({'id':identifier,'features':feature,'evidence':evidence})
    bounds={k:[min(e['features'][k] for e in examples),max(e['features'][k] for e in examples)] for k in NUMERIC}
    scales={k:max(hi-lo,abs((hi+lo)/2)*.1,1e-6) for k,(lo,hi) in bounds.items()}
    return {'version':1,'enabled':True,'profiles':profiles,'examples':examples,'bounds':bounds,'scales':scales,
            'neighbors':2,'max_distance':.6,'minimum_seed_speedup':1.02,'minimum_neighbor_geomean':1.15,
            'minimum_neighbor_speedup':1.05,'training_seeds':seeds,
            'description':'Two nearest compatible training scenarios, local feature bounds, conservative measured benefit; otherwise default.'}


def choose_profile(selector,vector):
    def fallback(reason,**details):return {'profile':'default','settings':{},'reason':reason,**details}
    if not selector.get('enabled'):return fallback('selector_disabled_after_calibration')
    if selector.get('version')==3:
        base=choose_profile(selector['base'],vector)
        for region in selector['certificates']:
            if (base['profile']==region['base_profile'] and vector.get('discrete')==region['discrete']
                    and all(vector.get(k)==v for k,v in region['semantics'].items())
                    and all(lo-1e-10<=vector[k]<=hi+1e-10 for k,(lo,hi) in region['box'].items())):
                return {**base,'profile':region['name'],'formulation':region['formulation'],
                        'operators':region['operators'],'reason':'paired_operator_support',
                        'training_cases':region['training_cases']}
        return {**base,'operators':[],'base_reason':base['reason'],'reason':'retain_v2'}
    if selector.get('version')==2 and selector.get('regions'):
        # Each expert must pass its own evidence and distance gates independently.
        matches=[choose_profile(s,vector) for s in selector['regions']]
        eligible=[d for d in matches if d['profile']!='default']
        if not eligible:
            return fallback('no_supported_region',region_reasons=[d['reason'] for d in matches])
        return max(eligible,key=lambda d:(d['training_neighbor_geomean'],d['profile']))
    if selector.get('version')!=1:return fallback('unsupported_selector_version')
    if any(type(vector.get(k)) not in (int,float) or not math.isfinite(vector[k]) for k in CATEGORICAL+NUMERIC):
        return fallback('missing_or_nonfinite_features')
    examples=[e for e in selector['examples'] if all(e['features'][k]==vector[k] for k in CATEGORICAL)]
    if len(examples)<selector['neighbors']:return fallback('unseen_structure_or_semantics')
    if any(not lo-1e-10<=vector[k]<=hi+1e-10 for k,(lo,hi) in selector['bounds'].items()):
        return fallback('outside_training_feature_range')
    def distance(e):return math.sqrt(sum(((vector[k]-e['features'][k])/selector['scales'][k])**2 for k in NUMERIC)/len(NUMERIC))
    nearest=sorted(examples,key=lambda e:(distance(e),e['id']))[:selector['neighbors']]
    detail={'neighbors':[e['id'] for e in nearest],'max_distance':max(map(distance,nearest))}
    if detail['max_distance']>selector['max_distance']:return fallback('no_close_training_support',**detail)
    # No extrapolation even inside the global training box.
    if any(not min(e['features'][k] for e in nearest)-1e-10<=vector[k]<=max(e['features'][k] for e in nearest)+1e-10 for k in NUMERIC):
        return fallback('outside_local_feature_range',**detail)
    accepted=[]
    for name,settings in selector['profiles'].items():
        if name=='default':continue
        evidence=[e['evidence'][name] for e in nearest]
        geo=math.exp(statistics.mean(math.log(e['median_speedup']) for e in evidence))
        if (all(e['valid'] and e['minimum_seed_speedup']>=selector['minimum_seed_speedup'] and
                e['median_speedup']>=selector['minimum_neighbor_speedup'] for e in evidence)
                and geo>=selector['minimum_neighbor_geomean']):accepted.append((geo,name,settings))
    if not accepted:return fallback('insufficient_consistent_training_benefit',**detail)
    gain,name,settings=max(accepted,key=lambda x:(x[0],x[1]))
    action=selector.get('joint_actions',{}).get(name,{})
    return {'profile':name,'settings':settings,'reason':'offline_local_profile',**action,
            'training_neighbor_geomean':gain,**detail}
