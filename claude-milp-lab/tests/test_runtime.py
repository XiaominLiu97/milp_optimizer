from pathlib import Path
import importlib.util
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.runner import run_instance, scrubbed_environment
from milp_lab.worker import execute, finite_number, validate_settings, validate_values


MODEL = '''from pyscipopt import Model
def build_model(params):
    m = Model()
    x = m.addVar("x", vtype="I", lb=0, ub=10)
    m.addCons(x >= params["demand"])
    m.setObjective(x, "minimize")
    return m
'''


def scip_available():
    try:
        import pyscipopt
        return True
    except ImportError:
        return False


class ValidationTests(unittest.TestCase):
    def test_reserved_and_nested_settings_rejected(self):
        for setting in ({"limits/gap": 1}, {"numerics/feastol": .1}, {"lp/threads": 4},
                        {"presolving": {"maxrounds": 0}}, {"x": float("nan")}):
            with self.assertRaises(ValueError):
                validate_settings(setting)
        self.assertEqual(validate_settings({"presolving/maxrounds": 0}), {"presolving/maxrounds": 0})

    def test_solution_values_need_exact_names_and_finite_values(self):
        for values in ({}, {"x": 1, "extra": 1}, {"x": float("nan")}, {"x": True}):
            with self.assertRaises(ValueError):
                validate_values(values, {"x"})
        self.assertIsNone(finite_number(float("inf")))

    def test_credentials_not_in_worker_environment(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "secret", "UPSTREAM_API_KEY": "secret", "MY_AUTH_TOKEN": "secret"}):
            env = scrubbed_environment()
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("UPSTREAM_API_KEY", env)
        self.assertNotIn("MY_AUTH_TOKEN", env)


@unittest.skipUnless(scip_available(), "PySCIPOpt runtime unavailable")
class RealRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.reference, self.candidate = self.root / "original", self.root / "candidate"
        for folder in (self.reference, self.candidate):
            folder.mkdir()
            (folder / "model.py").write_text(MODEL, encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def solve(self, **kwargs):
        return run_instance(self.candidate, self.reference, {"demand": 3}, time_limit=2, **kwargs)

    def test_real_subprocess_solve_and_original_validation(self):
        result = self.solve()
        self.assertEqual(result["status"], "optimal", result)
        self.assertTrue(result["feasible"], result)
        self.assertEqual(result["objective"], 3)
        self.assertEqual(result["mapped_solution"], {"x": 3.0})

    def test_original_constraint_violation_rejected(self):
        (self.candidate / "model.py").write_text(MODEL.replace('x >= params["demand"]', 'x >= 0'), encoding="utf-8")
        result = self.solve()
        self.assertFalse(result["feasible"], result)
        self.assertIn("original model", " ".join(result["verification_errors"]))

    def test_wrong_objective_rejected(self):
        (self.candidate / "model.py").write_text(MODEL.replace('m.setObjective(x,', 'm.setObjective(2*x,'), encoding="utf-8")
        result = self.solve()
        self.assertFalse(result["feasible"], result)
        self.assertIn("Objective mismatch", " ".join(result["verification_errors"]))

    def test_maximization_and_negative_objectives(self):
        maximum = MODEL.replace('m.setObjective(x, "minimize")', 'm.setObjective(-x, "maximize")')
        for folder in (self.candidate, self.reference):
            (folder / "model.py").write_text(maximum, encoding="utf-8")
        result = self.solve()
        self.assertTrue(result["feasible"], result)
        self.assertEqual(result["objective_sense"], "maximize")
        self.assertEqual(result["objective"], -3)

    def test_fractional_integer_assignment_rejected(self):
        (self.candidate / "mapping.py").write_text('def map_solution(params, values):\n    return {"x": 3.5}\n', encoding="utf-8")
        result = self.solve()
        self.assertFalse(result["feasible"])
        self.assertIn("integrality violation", " ".join(result["verification_errors"]))

    def test_duplicate_variable_names_rejected(self):
        duplicate = MODEL.replace('    return m', '    m.addVar("x")\n    return m')
        (self.candidate / "model.py").write_text(duplicate, encoding="utf-8")
        self.assertIn("unique", self.solve()["error"])

    def test_configure_cannot_override_resource_policy(self):
        plugin = 'def configure(model, params):\n    model.setParam("limits/solutions", 0)\n    model.setParam("numerics/feastol", 0.001)\n    model.setObjlimit(1)\n'
        (self.candidate / "solver.py").write_text(plugin, encoding="utf-8")
        result = self.solve()
        self.assertEqual(result["status"], "optimal", result)
        self.assertTrue(result["feasible"])

    def test_valid_variable_mapping(self):
        (self.candidate / "model.py").write_text(MODEL.replace('"x"', '"renamed"'), encoding="utf-8")
        (self.candidate / "mapping.py").write_text('def map_solution(params, values):\n    return {"x": values["renamed"]}\n', encoding="utf-8")
        self.assertTrue(self.solve()["feasible"])

    def test_missing_mapping_and_nonfinite_mapping_rejected(self):
        for body in ('{}', '{"x": float("nan")}'):
            (self.candidate / "mapping.py").write_text(f'def map_solution(params, values):\n    return {body}\n', encoding="utf-8")
            result = self.solve()
            self.assertFalse(result["feasible"])
            self.assertEqual(result["status"], "error")

    def test_reserved_settings_fail_closed(self):
        (self.candidate / "settings.json").write_text(json.dumps({"limits/gap": 1}), encoding="utf-8")
        result = self.solve()
        self.assertEqual(result["status"], "error")
        self.assertIn("Evaluator-controlled", result["error"])

    def test_builder_solve_rejected(self):
        (self.candidate / "model.py").write_text(MODEL.replace('    return m', '    m.optimize()\n    return m'), encoding="utf-8")
        self.assertIn("untransformed", self.solve()["error"])

    def test_timeout_of_hanging_builder(self):
        (self.candidate / "model.py").write_text('import time\ndef build_model(params):\n    time.sleep(30)\n', encoding="utf-8")
        result = self.solve(timeout_seconds=0.5)
        self.assertEqual(result["status"], "timeout", result)
        self.assertLess(result["wall_time"], 5)

    def test_infeasible_has_no_fake_solution(self):
        result = run_instance(self.candidate, self.reference, {"demand": 11}, time_limit=2)
        self.assertEqual(result["status"], "infeasible", result)
        self.assertFalse(result["feasible"])
        self.assertIsNone(result["objective"])
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
