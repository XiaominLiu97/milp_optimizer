"""Differential checks against the existing read-only TE-CCL SCIP formulation.

Run with PYTHONDONTWRITEBYTECODE=1 / python -B so original sources stay read-only.
Set TECCL_SOURCE to a different existing checkout if necessary.
"""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parents[1] / "examples" / "teccl_allgather"
SOURCE = Path(os.environ.get("TECCL_SOURCE", "D:/teccl/TE-CCL-main" if os.name == "nt" else "/mnt/d/teccl/TE-CCL-main"))


def load_adapter():
    spec = importlib.util.spec_from_file_location("teccl_standalone_adapter", PROJECT / "model.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scip_ready():
    try:
        import pyscipopt
        return True
    except ImportError:
        return False


def original_model(params):
    """Original source construction only; no encode_problem logging/solver IO."""
    sys.path.insert(0, str(SOURCE))
    try:
        from teccl import scip_backend as gp
        from teccl.input_data import UserInputParams, TopologyParams, InstanceParams, GurobiParams, Collective, ObjectiveType, EpochType, SolutionMethod
        from teccl.solvers.allgather import AllGatherFormulation
        from teccl.topologies.mesh import Mesh
        from teccl.topologies.dgx1 import DGX1
        from teccl.topologies.ndv2 import NDv2
        from teccl.topologies.dgx2 import DGX2
    finally:
        sys.path.pop(0)
    user = UserInputParams()
    user.topology = TopologyParams(**deepcopy(params["TopologyParams"]))
    user.instance = InstanceParams(**deepcopy(params["InstanceParams"]))
    user.gurobi = GurobiParams(output_flag=0)
    user.instance.collective = Collective(user.instance.collective)
    user.instance.objective_type = ObjectiveType(user.instance.objective_type)
    user.instance.epoch_type = EpochType(user.instance.epoch_type)
    user.instance.solution_method = SolutionMethod(user.instance.solution_method)
    topology = {"Mesh": Mesh, "DGX1": DGX1, "NDv2": NDv2, "DGX2": DGX2}[user.topology.name](user.topology)
    formulation = AllGatherFormulation(user, topology)
    formulation.model.scip.freeProb()
    formulation.model = gp.Model("AllGather_MILP")
    formulation.initialize_variables()
    formulation.destination_constraints()
    formulation.node_constraints()
    formulation.capacity_constraints()
    if params.get("use_one_less_epoch", False):
        formulation.use_one_less_epoch()
    if user.instance.symmetry:
        formulation.add_symmetry_constraints()
    formulation.model.setObjective(formulation.objective_formulation(user.instance.objective_type))
    return formulation.model.scip, formulation


def signature(model):
    variables = sorted((v.name, v.vtype(), v.getLbOriginal(), v.getUbOriginal(), v.getObj())
                       for v in model.getVars(transformed=False))
    constraints = []
    for constraint in model.getConss():
        handler = constraint.getConshdlrName()
        if handler == "linear":
            description = (model.getLhs(constraint), model.getRhs(constraint), tuple(sorted(model.getValsLinear(constraint).items())))
        elif handler == "indicator":
            linear = model.getLinearConsIndicator(constraint)
            description = (linear.name, model.getSlackVarIndicator(constraint).name,
                           model.getLhs(linear), model.getRhs(linear), tuple(sorted(model.getValsLinear(linear).items())))
        else:
            raise AssertionError(f"Unexpected constraint handler {handler}")
        constraints.append((constraint.name, handler, description))
    return variables, sorted(constraints), model.getObjectiveSense(), model.getObjoffset()


@unittest.skipUnless(scip_ready(), "PySCIPOpt unavailable")
class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.adapter = load_adapter()
        cls.params = json.loads((PROJECT / "params.json").read_text())

    def test_default_mesh_matches_known_original_objective(self):
        model = self.adapter.build_model(self.params)
        model.hideOutput()
        self.assertEqual(int(model.getStage()), 1)
        model.setParam("limits/time", 10)
        model.optimize()
        self.assertEqual(str(model.getStatus()), "optimal")
        self.assertAlmostEqual(model.getObjVal(), -4600)
        self.assertTrue(model.checkSol(model.getBestSol(), completely=True, original=True))
        model.freeProb()

    def test_preserves_original_topology_semantics(self):
        mesh = self.adapter.describe(self.params)
        self.assertGreater(mesh["capacity"][1][2], 0, "Preserve adjacent-index cross-row Mesh links")
        ndv2 = json.loads((PROJECT / "params.ndv2.json").read_text())
        description = self.adapter.describe(ndv2)
        self.assertEqual(description["switch_indices"], [0])
        self.assertEqual(description["demand_endpoints"], list(range(1, 16)))
        self.assertEqual(description["nonlocal_demands"], 210)
        self.assertAlmostEqual(description["epoch_duration"], .005)

    def test_repeated_builds_do_not_share_parameter_state(self):
        changed = deepcopy(self.params)
        changed["InstanceParams"]["num_chunks"] = 2
        self.assertEqual(self.adapter.describe(changed)["nonlocal_demands"], 24)
        self.assertEqual(self.adapter.describe(self.params)["nonlocal_demands"], 12)

    def test_rejects_unsupported_outer_scheduler_and_io(self):
        for field, value in (("num_epochs", -1), ("solution_method", 2), ("collective", 2), ("objective_type", 4), ("warmstart", "file.sol")):
            params = deepcopy(self.params)
            params["InstanceParams"][field] = value
            with self.assertRaises(ValueError):
                self.adapter.build_model(params)

    def test_schema_validates_all_supplied_workloads(self):
        import jsonschema
        schema = json.loads((PROJECT / "domain.json").read_text())
        validator = jsonschema.Draft202012Validator(schema)
        for name in ("params.json", "params.ndv2.json"):
            validator.validate(json.loads((PROJECT / name).read_text()))
        for name in ("instances.json", "instances.ndv2.json"):
            instances = json.loads((PROJECT / name).read_text())
            seen = set()
            for rows in instances.values():
                for row in rows:
                    validator.validate(row["params"])
                    key = json.dumps(row["params"], sort_keys=True)
                    self.assertNotIn(key, seen)
                    seen.add(key)

    def test_small_benchmark_instances_are_feasible_and_optimal(self):
        instances = json.loads((PROJECT / "instances.json").read_text())
        for rows in instances.values():
            for row in rows:
                with self.subTest(instance=row["id"]):
                    model = self.adapter.build_model(row["params"])
                    model.hideOutput()
                    model.setParam("limits/time", 10)
                    model.optimize()
                    self.assertEqual(str(model.getStatus()), "optimal")
                    model.freeProb()


@unittest.skipUnless(scip_ready() and (SOURCE / "teccl" / "solvers" / "allgather.py").is_file(), "Original TE-CCL checkout/PySCIPOpt unavailable")
class DifferentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.adapter = load_adapter()
        cls.params = json.loads((PROJECT / "params.json").read_text())

    def compare_structure(self, params):
        ported = self.adapter.build_model(params)
        original, formulation = original_model(params)
        self.assertEqual(signature(ported), signature(original))
        self.assertEqual(self.adapter.describe(params)["epoch_duration"], formulation.epoch_duration)
        return ported, original

    def test_exact_linear_rows_bounds_types_and_objective_for_three_objectives(self):
        for objective in (1, 2, 3):
            with self.subTest(objective=objective):
                params = deepcopy(self.params)
                params["InstanceParams"]["objective_type"] = objective
                ported, original = self.compare_structure(params)
                for model in (ported, original):
                    model.hideOutput()
                    model.setParam("limits/time", 10)
                    model.optimize()
                    self.assertEqual(str(model.getStatus()), "optimal")
                self.assertAlmostEqual(ported.getObjVal(), original.getObjVal())
                # Check the ported incumbent against independently built upstream constraints.
                values = {v.name: ported.getSolVal(ported.getBestSol(), v) for v in ported.getVars(transformed=False)}
                solution = original.createOrigSol()
                for var in original.getVars(transformed=False):
                    original.setSolVal(solution, var, values[var.name])
                self.assertTrue(original.checkSol(solution, completely=True, original=True))
                original.freeSol(solution)
                ported.freeProb()
                original.freeProb()

    def test_latency_multiepoch_and_shorter_horizon_constraints(self):
        params = deepcopy(self.params)
        params["TopologyParams"]["alpha"] = [.0007, 0]
        params["InstanceParams"].update(epoch_type=3, epoch_duration=.0003125, num_epochs=7, switch_to_gpu_link_on=True)
        ported, original = self.compare_structure(params)
        ported.freeProb()
        original.freeProb()
        params = deepcopy(self.params)
        params["use_one_less_epoch"] = True
        ported, original = self.compare_structure(params)
        ported.freeProb()
        original.freeProb()

    def test_ndv2_original_switch_semantics_rows_and_objective(self):
        params = json.loads((PROJECT / "params.ndv2.json").read_text())
        params["InstanceParams"]["num_epochs"] = 3  # Structural equality, not a claim of feasible scheduling.
        for copy_switch in (False, True):
            for second_link in (False, True):
                with self.subTest(copy=copy_switch, second_link=second_link):
                    params["InstanceParams"].update(switch_copy=copy_switch, switch_to_gpu_link_on=second_link)
                    ported, original = self.compare_structure(params)
                    ported.freeProb()
                    original.freeProb()

    def test_dgx1_and_dgx2_structure(self):
        for name, chassis in (("DGX1", 1), ("DGX2", 2)):
            params = deepcopy(self.params)
            params["TopologyParams"].update(name=name, chassis=chassis)
            params["InstanceParams"].update(num_epochs=2, epoch_type=2)
            ported, original = self.compare_structure(params)
            ported.freeProb()
            original.freeProb()


if __name__ == "__main__":
    unittest.main()
