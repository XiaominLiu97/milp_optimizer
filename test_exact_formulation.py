"""Differential exact-optimum and lifted original-model feasibility tests."""
import copy
import importlib.util
import json
from itertools import product
from pathlib import Path
import tempfile
from teccl.input_data import (UserInputParams, TopologyParams, GurobiParams,
                              InstanceParams, ObjectiveType)
from teccl.solvers.allgather import AllGatherFormulation
from teccl.topologies.mesh import Mesh
from teccl.topologies.ndv2 import NDv2
from teccl.input_data import EpochType
from teccl.scip_backend import Model

spec = importlib.util.spec_from_file_location('baseline_ag', 'tmp/exact_perf_baseline/teccl/solvers/allgather.py')
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)
rows = []
cases = [
    (False, True, False, True, 1, 4), (False, True, False, True, 2, 6),
    (True, True, False, True, 1, 5), (True, False, False, True, 1, 5),
    (True, True, True, True, 1, 5), (True, True, False, False, 1, 5),
    (False, True, False, True, 1, 1)]
for (switch, copying, symmetry, instant, chunks, horizon), early in product(cases, (False, True)):
    for objective in (ObjectiveType.PAPER, ObjectiveType.TOTAL_DEMAND, ObjectiveType.BINARY_USED_EPOCHS):
        u = UserInputParams()
        u.topology = TopologyParams(name='Mesh', side_length=2, chunk_size=0.0625)
        u.gurobi = GurobiParams(output_flag=0, mip_gap=0, time_limit=20/3600)
        u.instance = InstanceParams(num_epochs=horizon, num_chunks=chunks, objective_type=objective,
                                    switch_copy=copying, symmetry=symmetry, switch_to_gpu_link_on=not instant)
        topology = Mesh(u.topology)
        if switch:
            topology.switch_indices = [0]
        old = baseline.AllGatherFormulation(copy.deepcopy(u), topology)
        new = AllGatherFormulation(copy.deepcopy(u), topology)
        old.encode_problem(use_one_less_epoch=early)
        new.encode_problem(use_one_less_epoch=early)
        assert old.model.Status == new.model.Status, (old.model.Status, new.model.Status)
        assert new.model.Status in (2, 3), 'Unproved differential result'
        if new.model.SolCount:
            assert abs(old.model.ObjVal - new.model.ObjVal) < 1e-6
            assert new.model.scip.checkSol(new.model.scip.getBestSol(), original=True, completely=True)
            # Fix physical variables in the old formulation. SCIP must be able to
            # extend the new schedule to all original auxiliaries at the same cost.
            cost = new.model.ObjVal
            values = {v.varName: v.x for v in new.model.getVars()
                      if v.varName.startswith(('flow_', 'buffer_', 'total_demand_', 'epoch_used_'))}
            old.model.scip.freeTransform()
            for v in old.model.getVars():
                if v.varName in values:
                    old.model.scip.fixVar(v.expr, round(values[v.varName]))
            old.model.optimize()
            assert old.model.Status == 2 and abs(old.model.ObjVal - cost) < 1e-6
        rows.append(dict(switch=switch, copying=copying, symmetry=symmetry, instant=instant,
                         chunks=chunks, horizon=horizon, early=early, objective=objective.name, status=new.model.Status))

# Lift the actual 210-demand NDv2 solution into the frozen original formulation.
u = UserInputParams()
u.topology = TopologyParams(name='NDv2', chassis=2, chunk_size=0.0625)
u.gurobi = GurobiParams(output_flag=0, mip_gap=0, time_limit=30/3600)
u.instance = InstanceParams(num_epochs=11, epoch_type=EpochType.SLOWEST_LINK)
topology = NDv2(u.topology)
new = AllGatherFormulation(copy.deepcopy(u), topology)
new.encode_problem()
assert new.model.Status == 2
cost = new.model.ObjVal
values = {v.varName: v.x for v in new.model.getVars()
          if v.varName.startswith(('flow_', 'buffer_', 'total_demand_', 'epoch_used_'))}
class Built(Exception):
    pass
def build_only(self):
    raise Built()
optimize = Model.optimize
old = baseline.AllGatherFormulation(copy.deepcopy(u), topology)
try:
    Model.optimize = build_only
    old.encode_problem()
except Built:
    pass
finally:
    Model.optimize = optimize
for v in old.model.getVars():
    if v.varName in values:
        old.model.scip.fixVar(v.expr, round(values[v.varName]))
old.model.optimize()
assert old.model.Status == 2 and abs(old.model.ObjVal-cost) < 1e-6
assert old.model.scip.checkSol(old.model.scip.getBestSol(), original=True, completely=True)
assert new.find_demand_satisfied_k() + 1 == 10

# The file warm start is exercised at the actual pre-optimize call site.
with tempfile.TemporaryDirectory() as tmp:
    first = Model('start')
    x = first.addVar(0, 1, 'B', 'x')
    first.addConstr(x == 1)
    first.setParam('OutputFlag', 0)
    first.optimize()
    path = str(Path(tmp) / 'start.sol')
    first.write(path)
    second = Model('start')
    y = second.addVar(0, 1, 'B', 'x')
    second.addConstr(y == 1)
    second.setParam('OutputFlag', 0)
    assert second.read(path)
    assert second.SolCount > 0
    second.optimize()
    assert second.Status == 2 and y.x == 1
    invalid = Model('invalid')
    z = invalid.addVar(0, 1, 'B', 'x')
    invalid.addConstr(z == 0)
    try:
        invalid.read(path)
        raise AssertionError('Invalid warm start accepted')
    except ValueError:
        pass
Path('results/exact_perf/regression.json').write_text(json.dumps(rows, indent=2))
print(f'PASS: {len(rows)} exact differential cases, original-model lifts, warm-start acceptance/rejection')
