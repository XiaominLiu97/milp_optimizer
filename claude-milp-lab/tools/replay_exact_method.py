"""Local deterministic method replay; explicitly NOT an LLM/agent result."""
from pathlib import Path
import ast
import json
import sys
import textwrap
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from milp_lab.storage import copy_candidate, read_json, write_json, fingerprint
from milp_lab.runner import run_instance

reference = ROOT/'examples/teccl_exact_team'
out = ROOT/'runs/exact-method-local-replay'
candidate = out/'candidate'
if candidate.exists():
    raise FileExistsError('Replay is immutable; choose a new directory for a new experiment')
copy_candidate(reference,candidate)
source = (candidate/'model.py').read_text()
replacement = (ROOT.parent/'TE-CCL-main/teccl/solvers/allgather.py').read_text()
def methods(code):
    cls = next(n for n in ast.parse(code).body if isinstance(n,ast.ClassDef) and n.name=='AllGatherFormulation')
    return {n.name:n for n in cls.body if isinstance(n,ast.FunctionDef)}
old, new = methods(source), methods(replacement)
lines = source.splitlines(keepends=True)
for name in sorted(('node_constraint_helper','use_one_less_epoch'), key=lambda k:old[k].lineno, reverse=True):
    body = textwrap.indent(ast.get_source_segment(replacement,new[name]),'    ')
    # get_source_segment retains original indentation after the first line.
    body = '    '+ast.get_source_segment(replacement,new[name])+'\n'
    lines[old[name].lineno-1:old[name].end_lineno] = [body]
(candidate/'model.py').write_text(''.join(lines))
(candidate/'mapping.py').write_text('''def map_solution(params, values):
    result = dict(values)
    maxima = {}
    for name, value in values.items():
        if name.startswith('flow_'):
            _, s, i, j, c, k = name.split('_')
            key = f'aux_var_{s}_{i}_{c}_{k}'
            maxima[key] = max(maxima.get(key, 0.0), value)
    tp = params.get('TopologyParams', {})
    ip = params.get('InstanceParams', {})
    top = tp.get('name', 'DGX1')
    switches = {0, 17} if top == 'DGX2' else ({0} if top == 'NDv2' else set())
    for name in values:
        if name.startswith('buffer_'):
            _, s, i, c, k = name.split('_')
            if int(i) in switches and not ip.get('switch_copy', True):
                continue
            key = f'aux_var_{s}_{i}_{c}_{k}'
            result.setdefault(key, maxima.get(key, 0.0))
    if params.get('use_one_less_epoch', False) and not ip.get('switch_to_gpu_link_on', False):
        epoch = ip['num_epochs'] - 2
        result['aux_var_switch_gpu'] = min(value for name,value in values.items()
            if name.startswith('total_demand_') and int(name.rsplit('_',1)[1]) == epoch)
    return result
''')
manifest = {'mode':'deterministic_local_replay_not_agent_generated',
    'source_hashes':fingerprint(reference), 'candidate_hashes':fingerprint(candidate),
    'transforms':['node max projection','fixed-one min projection'], 'rows':[]}
cases = read_json(reference/'instances.json')['train']
cases += [read_json(reference/'regression.json')['instance']]
for case in cases:
    pair = {'id':case['id']}
    for label,path in [('baseline',reference),('candidate',candidate)]:
        row = run_instance(path,reference,case['params'],time_limit=30,gap_limit=0,seed=0,timeout_seconds=75)
        pair[label] = {k:v for k,v in row.items() if k not in {'solution','mapped_solution','stdout','stderr','scip_log','ldst_parameter_catalog'}}
        assert not row.get('error') and not row.get('verification_errors'), (case['id'],row.get('error'),row.get('verification_errors'))
        print(case['id'],label,row['status'],row.get('solve_time'),row.get('process_wall_time'),flush=True)
    manifest['rows'].append(pair)
    write_json(out/'measurements.json',manifest)
print('Local deterministic replay complete; no model API calls were made')
