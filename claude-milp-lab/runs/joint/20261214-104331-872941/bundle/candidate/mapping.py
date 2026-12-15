RECIPES = ('demand_and', 'fixed_min', 'max_projection')
from model import describe, normalized_input


def map_solution(params, values):
    out = dict(values)
    meta = describe(params)
    user = normalized_input(params)
    switches = set(meta['switch_indices'])
    if 'max_projection' in RECIPES:
        maxima = {}
        for name, value in values.items():
            if name.startswith('flow_'):
                _, s, i, j, c, k = name.split('_')
                key = f'aux_var_{s}_{i}_{c}_{k}'
                maxima[key] = max(maxima.get(key, 0.0), value)
        for name in values:
            if name.startswith('buffer_'):
                _, s, i, c, k = name.split('_')
                if int(i) in switches and not user.instance.switch_copy:
                    continue
                key = f'aux_var_{s}_{i}_{c}_{k}'
                out.setdefault(key, maxima.get(key, 0.0))
    if 'fixed_min' in RECIPES and params.get('use_one_less_epoch', False) and not user.instance.switch_to_gpu_link_on:
        k = meta['num_epochs'] - 2
        demands = [value for name,value in values.items()
                   if name.startswith('total_demand_') and int(name.rsplit('_',1)[1]) == k]
        out['aux_var_switch_gpu'] = min(demands)
    if 'demand_and' in RECIPES and user.instance.objective_type.value == 2:
        tail = f"{meta['nodes']-1}_{meta['nodes']-1}_{user.instance.num_chunks-1}"
        groups = {k:[] for k in range(meta['num_epochs'])}
        for name,value in values.items():
            if name.startswith('total_demand_'):
                groups[int(name.rsplit('_',1)[1])].append(value)
        for k,demands in groups.items():
            out.pop(f'all_demands_complete_{k}', None)
            a = sum(demands) - len(demands) + 1
            b = max(a, 0.0)
            out[f'aux_var_obj1_{tail}_{k}'] = a
            out[f'aux_var_obj2_{tail}_{k}'] = b
            constraint = f'obj2_s_{meta["nodes"]-1}_i_{meta["nodes"]-1}_c_{user.instance.num_chunks-1}_k_{k}'
            for index, value in enumerate((a, 0.0)):
                out[f'{constraint}_select_{index}'] = float(index == (0 if a >= 0 else 1))
                out[f'indslack_{constraint}_equal_{index}'] = b - value
    return out
