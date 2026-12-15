"""Source appended identically to original and optimized standalone adapters.

The frozen AllGather algebra is unchanged. Overrides affect the actual topology
before the formulation derives its epoch duration and latency/capacity indices.
"""
SOURCE = '''

# Explicit production topology overrides, shared by reference and candidate.
_base_normalized_input = normalized_input
_OVERRIDE_FIELDS = {'latency_scale', 'bandwidth_scale', 'latency_us', 'link_overrides'}

def _nonnegative_number(value, name, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(name + ' must be a finite ' + ('positive' if positive else 'nonnegative') + ' number')

def normalized_input(params):
    if not isinstance(params, dict) or not isinstance(params.get('TopologyParams', {}), dict):
        raise ValueError('Expected a parameter object with TopologyParams')
    topo = params.get('TopologyParams', {})
    for field in ('bandwidth_scale', 'latency_scale'):
        _nonnegative_number(topo.get(field, 1), field, positive=field == 'bandwidth_scale')
    if 'latency_us' in topo:
        _nonnegative_number(topo['latency_us'], 'latency_us')
    links = topo.get('link_overrides', [])
    if not isinstance(links, list) or len(links) > 4096:
        raise ValueError('link_overrides must be a list with at most 4096 entries')
    seen = set()
    for link in links:
        if not isinstance(link, dict) or set(link) - {'src', 'dst', 'bandwidth_GBps', 'latency_us'} or not {'src', 'dst'} <= set(link):
            raise ValueError('Invalid directed link override')
        if type(link['src']) is not int or type(link['dst']) is not int or min(link['src'], link['dst']) < 0:
            raise ValueError('Link indices must be nonnegative integers')
        key = (link['src'], link['dst'])
        if key in seen:
            raise ValueError('Duplicate directed link override')
        seen.add(key)
        for field in ('bandwidth_GBps', 'latency_us'):
            if field in link:
                _nonnegative_number(link[field], field, positive=field == 'bandwidth_GBps')
    plain = dict(params)
    plain['TopologyParams'] = {k: v for k, v in topo.items() if k not in _OVERRIDE_FIELDS}
    return _base_normalized_input(plain)

def make_formulation(params):
    user = normalized_input(params)
    topology = {'Mesh': Mesh, 'DGX1': DGX1, 'NDv2': NDv2, 'DGX2': DGX2}[user.topology.name](user.topology)
    options = params.get('TopologyParams', {})
    for i, row in enumerate(topology.capacity):
        for j, capacity in enumerate(row):
            if capacity <= 0:
                continue
            topology.capacity[i][j] *= options.get('bandwidth_scale', 1)
            topology.alpha[i][j] *= options.get('latency_scale', 1)
            if 'latency_us' in options:
                topology.alpha[i][j] = options['latency_us'] * 1e-6
    for link in options.get('link_overrides', []):
        i, j = link['src'], link['dst']
        if max(i, j) >= len(topology.capacity) or topology.capacity[i][j] <= 0:
            raise ValueError('Override must refer to an existing directed link')
        if 'bandwidth_GBps' in link:
            topology.capacity[i][j] = link['bandwidth_GBps'] / user.topology.chunk_size
        if 'latency_us' in link:
            topology.alpha[i][j] = link['latency_us'] * 1e-6
    topology.epoch_duration_fast_link = 0.0
    topology.epoch_duration_slow_link = 0.0
    topology.get_epoch_duration_fast_link()
    topology.get_epoch_duration_slow_link()
    return AllGatherFormulation(user, topology)
'''


def extend_schema(schema):
    import copy
    schema=copy.deepcopy(schema)
    props=schema['properties']['TopologyParams']['properties']
    props.update(bandwidth_scale={'type':'number','exclusiveMinimum':0},
        latency_scale={'type':'number','minimum':0},latency_us={'type':'number','minimum':0},
        link_overrides={'type':'array','maxItems':4096,'items':{'type':'object','additionalProperties':False,
            'required':['src','dst'],'properties':{'src':{'type':'integer','minimum':0},'dst':{'type':'integer','minimum':0},
                'bandwidth_GBps':{'type':'number','exclusiveMinimum':0},'latency_us':{'type':'number','minimum':0}}}})
    return schema
