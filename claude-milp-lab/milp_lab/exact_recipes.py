"""Fail-closed compiler for documented TECCL transformations, not a solver.

Agents approve scoped proof cards. This compiler owns code generation and lifting;
all production solutions still come from SCIP and are checked against the reference.
"""
import ast
import hashlib
import json
from pathlib import Path
import textwrap
from itertools import product

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT/'recipes/teccl_exact_v1.json'


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def methods(source):
    cls = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == 'AllGatherFormulation')
    return {n.name:n for n in cls.body if isinstance(n, ast.FunctionDef)}


def canonical(node):
    def encode(value):
        if isinstance(value, ast.AST):
            return {'node':type(value).__name__, **{k:encode(v) for k,v in ast.iter_fields(value)
                if not (k == 'type_params' and not v)}}
        if isinstance(value,list):return [encode(v) for v in value]
        return value
    return json.dumps(encode(node),sort_keys=True,separators=(',',':'),ensure_ascii=False)


def catalog():
    return json.loads(CATALOG.read_text(encoding='utf-8'))


def inspect_source(source):
    data = catalog()
    if digest(source) != data['reference_model_sha256']:
        raise ValueError('Recipe catalog does not match the frozen reference; recertification required')
    tree = methods(source)
    for rule in data['rules']:
        if digest(canonical(tree[rule['method']])) != rule['before_ast_sha256']:
            raise ValueError(f"Source precondition mismatch: {rule['id']}")
    return data


def proof_evidence(rule):
    """Small executable algebra and source facts, not LLM assertions."""
    if rule['id']=='max_projection':
        cases=[]
        for incoming,f1,f2 in product(range(3),range(2),range(2)):
            cases.append({'incoming':incoming,'outgoing':[f1,f2],
                          'original':max(f1,f2)<=incoming,'projected':f1<=incoming and f2<=incoming})
        assert all(c['original']==c['projected'] for c in cases)
        def symmetric_body(text):
            return next(n for n in ast.walk(ast.parse(text)) if isinstance(n,ast.If)
                        and ast.unparse(n.test)=='self.user_input.instance.symmetry')
        retained=canonical(symmetric_body(rule['before_method']))==canonical(symmetric_body(rule['after_method']))
        if not retained:raise ValueError('Symmetric equality branch changed')
        return {'exhaustive_two_link_cases':cases,'symmetric_equality_AST_unchanged':retained,
            'branch_table':[
                {'guard':'GPU','old':'aux=max(outgoing), buffer>=aux','new':'each flow<=buffer'},
                {'guard':'switch and not switch_copy','old':'incoming>=sum(outgoing)','new':'unchanged sum'},
                {'guard':'switch and switch_copy and not symmetry','old':'incoming>=max(outgoing)','new':'each flow<=incoming'},
                {'guard':'switch and switch_copy and symmetry','old':'aux=max(outgoing), incoming==aux','new':'same auxiliary and equality retained'}],
            'counterexample_check':'incoming=0, outgoing=[1,1] violates BOTH projected inequalities (0>=1 is false), so is rejected by both models',
            'empty_outgoing':'max=0; projected conjunction empty; incoming and buffer are nonnegative'}
    cases=[]
    for n in range(1,5):
        for values in product((0,1),repeat=n):
            before=(min(values)==1) if rule['id']=='fixed_min' else max(sum(values)-n+1,0)
            after=all(v==1 for v in values) if rule['id']=='fixed_min' else min(values)
            assert before==after
            cases.append({'demands':list(values),'original':before,'replacement':after})
    return {'finite_binary_cases':len(cases),'all_cases_equal':True,
            'scope':'finite check supplements the stated algebraic identity, not a full formal proof',
            'variable_types':'demand variables are 0/1 integer; removed auxiliaries are continuous, not binary'}


def compile_model(source, approved):
    data = inspect_source(source)
    ids = {r['id'] for r in data['rules']}
    if not set(approved) <= ids or len(set(approved)) != len(approved):
        raise ValueError('Unknown or duplicate recipe')
    tree = methods(source)
    lines = source.splitlines(keepends=True)
    selected = [r for r in data['rules'] if r['id'] in approved]
    for rule in sorted(selected, key=lambda r:tree[r['method']].lineno, reverse=True):
        node = tree[rule['method']]
        body = textwrap.indent(rule['after_method'], '    ')+'\n'
        lines[node.lineno-1:node.end_lineno] = [body]
    result = ''.join(lines)
    compile(result, 'model.py', 'exec')
    # Nonselected methods and all module-level declarations must stay identical.
    changed = methods(result)
    for name, node in tree.items():
        if name not in {r['method'] for r in selected} and canonical(node) != canonical(changed[name]):
            raise ValueError(f'Unexpected method change: {name}')
    return result


def mapping_source(approved):
    # No node-count tables, solution caches or topology guesses. Metadata comes
    # from the unchanged original constructors; indices come from physical vars.
    return f'RECIPES = {tuple(sorted(approved))!r}\n'+'''from model import describe, normalized_input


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
'''


def compile_candidate(reference, destination, approved):
    from .storage import copy_candidate, fingerprint, write_json
    reference, destination = Path(reference), Path(destination)
    source = (reference/'model.py').read_text(encoding='utf-8-sig')
    result = compile_model(source, approved)
    copy_candidate(reference, destination)
    (destination/'model.py').write_text(result, encoding='utf-8')
    (destination/'mapping.py').write_text(mapping_source(approved), encoding='utf-8')
    record = {'mode':'agent_selected_certified_templates', 'recipes':list(approved),
              'code_author':'deterministic recipe compiler; not free-form model output',
              'catalog_sha256':hashlib.sha256(CATALOG.read_bytes()).hexdigest(),
              'reference_sha256':fingerprint(reference), 'candidate_sha256':fingerprint(destination)}
    write_json(destination/'recipe_manifest.json',record)
    return destination
