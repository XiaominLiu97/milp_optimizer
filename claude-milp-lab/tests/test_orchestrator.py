import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.orchestrator import DEFAULTS, agent_metrics, load_config, optimize
from milp_lab.storage import read_json, write_json


class FixtureBackend:
    def __init__(self):
        self.calls = []

    def call(self, role, context, workdir):
        self.calls.append((role, copy.deepcopy(context)))
        files = []
        if role == "formulation":
            files = [{"path": "model.py", "content": "def build_model(params):\n    return None\n# candidate"}]
        return dict(summary="test proposal", files=files, assumptions=[], risks=[], approve=True)


class ControllerTests(unittest.TestCase):
    def project(self, root):
        path = root / "input"
        path.mkdir()
        (path / "model.py").write_text("def build_model(params): return None\n")
        write_json(path / "domain.json", {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]})
        write_json(path / "instances.json", {split: [{"id": split, "params": {"n": i}}]
                   for i, split in enumerate(("train", "validation", "test"), 1)})
        return path

    def run_fixture(self, root, fail_holdout):
        backend = FixtureBackend()

        def fake_run(candidate, reference, params, **kwargs):
            changed = Path(candidate) != Path(reference)
            objective = 11 if changed and params["n"] == 3 and fail_holdout else 10
            return dict(status="optimal", objective=objective, objective_sense="minimize", feasible=True,
                        verification_errors=[], gap=0, wall_time=1 if changed else 4,
                        solution={"large_vector": 1}, mapped_solution={"large_vector": 1})

        config = {**DEFAULTS, "rounds": 1, "seeds": [0]}
        with patch("milp_lab.runner.run_instance", side_effect=fake_run), patch("milp_lab.exporter.export_bundle") as export:
            run = optimize(self.project(root), config, root / "runs", backend=backend)
        return read_json(run / "release.json"), backend, export

    def test_holdout_regression_exports_baseline_and_never_retrains(self):
        with tempfile.TemporaryDirectory() as temp:
            release, backend, export = self.run_fixture(Path(temp), fail_holdout=True)
        self.assertFalse(release["improved"])
        self.assertEqual(release["selected"], "baseline")
        self.assertEqual(export.call_args.args[0], export.call_args.args[1])
        for role, context in backend.calls:
            if role in {"diagnostic", "formulation", "tuning", "heuristic", "verifier"}:
                self.assertTrue(all(row["params"]["n"] == 1 for row in context["instances"]))
                self.assertTrue(all("solution" not in row and "mapped_solution" not in row
                                    for row in context.get("measurements", [])))
        self.assertEqual(sum(role == "formulation" for role, _ in backend.calls), 1)

    def test_passing_candidate_exported_only_after_holdout(self):
        with tempfile.TemporaryDirectory() as temp:
            release, _, export = self.run_fixture(Path(temp), fail_holdout=False)
        self.assertTrue(release["improved"])
        self.assertEqual(release["selected"], "r1-formulation")
        self.assertNotEqual(export.call_args.args[0], export.call_args.args[1])

    def test_invalid_config_nonfinite_limits(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "config.json"
            file.write_text('{"time_limit": NaN}')
            with self.assertRaises(ValueError):
                load_config(file)

    def test_metrics_do_not_mutate_evidence(self):
        raw = [{"objective": 5, "solution": {"x": 1}, "mapped_solution": {"x": 1}}]
        self.assertEqual(agent_metrics(raw), [{"objective": 5}])
        self.assertIn("solution", raw[0])
