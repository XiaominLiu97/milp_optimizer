"""Freeze the known Codex transformations with explicit provenance.

This is a development-time distillation step, not an agent discovery or benchmark.
The runtime compiler cannot read an unfrozen expert checkout.
"""
from pathlib import Path
import ast
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from milp_lab.exact_recipes import methods,canonical,digest
from milp_lab.storage import write_json

reference=ROOT/'examples/teccl_topology_split_v1/model.py'
expert=ROOT.parent/'TE-CCL-main/teccl/solvers/allgather.py'
before=reference.read_text(encoding='utf-8')
after=expert.read_text(encoding='utf-8')
old,new=methods(before),methods(after)
specs=[('max_projection','node_constraint_helper',
    'a=max(f), a<=b is equivalent to all f<=b; lift a=max(f). Keep symmetric equality and no-copy sums unchanged.',
    ['auxiliary has no other consumer or objective coefficient','flows are nonnegative','copy case b=1,f1=f2=1 remains feasible','switch membership from original constructors']),
    ('fixed_min','use_one_less_epoch',
    'For binary demands, min(d)=1 iff every d=1. Lift removed auxiliary to min(d). Preserve time index and switch-to-GPU guard.',
    ['demands are binary','original list is nonempty','epoch index remains num_epochs-2']),
    ('demand_and','objective_formulation',
    'For binary demands, max(sum(d)-(n-1),0)=AND(d). Use min(d) binary linear hull. Lift original obj1/obj2, selectors and indicator slacks.',
    ['demands are binary','empty demand case has value 1','other objective branches unchanged'])]
rules=[]
for ident,method,theorem,obligations in specs:
    rules.append(dict(id=ident,method=method,theorem=theorem,obligations=obligations,
        before_ast_sha256=digest(canonical(old[method])),
        before_method=ast.unparse(old[method]),after_method=ast.unparse(new[method])))
write_json(ROOT/'recipes/teccl_exact_v1.json',dict(version=1,
    provenance='Distilled from prior Codex exact MILP optimization; runtime agents select/review these templates, not independently rediscover their code.',
    reference_model_sha256=digest(before),expert_source_sha256=digest(after),rules=rules))
print('Frozen 3 exact transformation templates with source fingerprints')
