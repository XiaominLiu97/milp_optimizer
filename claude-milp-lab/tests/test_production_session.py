import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.exporter import export_bundle


def _load(path):
    spec = importlib.util.spec_from_file_location("test_production_package", path / "solve.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ProductionSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.release = self.root / "release"
        self.model = self.root / "model"
        self.model.mkdir()
        (self.model / "model.py").write_text("def build_model(params): return None", encoding="utf-8")
        (self.model / "domain.json").write_text(json.dumps({"type": "object", "required": ["x"]}), encoding="utf-8")
        export_bundle(self.model, self.model, self.release, {})
        self.api = _load(self.release)
        self.good = dict(status="optimal", objective=1, original_objective=1, gap=0,
                         feasible=True, verification_errors=[], mapped_solution={"x": 1})

    def test_exact_key_time_limit_and_mutation_isolation(self):
        with self.api.open_session() as session, patch.object(self.api, "_run_worker",
                side_effect=lambda *a: copy.deepcopy(self.good)) as worker:
            first = session.solve({"x": 1}, 3)
            first["mapped_solution"]["x"] = 7
            self.assertEqual(session.solve({"x": 1}, 3)["mapped_solution"], {"x": 1})
            self.assertEqual(worker.call_count, 1)
            session.solve({"x": 1}, 4)
            session.solve({"x": 2}, 3)
            self.assertEqual(worker.call_count, 3)
            self.assertEqual(session.cache_info()["hits"], 1)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            session.solve({"x": 1})

    def test_lru_and_oversized_and_disabled(self):
        for capacity, size, expected in ((1, 10000, 3), (8, 1, 3), (0, 10000, 3), (2, 10000, 2)):
            with self.subTest(capacity=capacity,size=size), self.api.open_session(capacity, size) as session, patch.object(
                    self.api, "_run_worker", return_value=self.good) as worker:
                for x in (1,2,1):
                    session.solve({"x": x})
                self.assertEqual(worker.call_count, expected)
                self.assertLessEqual(session.cache_info()["bytes"], size)
            self.assertEqual(session.cache_info()["entries"], 0)

    def test_nonoptimal_unchecked_and_failed_results_are_never_cached(self):
        for change in ({"status":"timelimit"}, {"feasible":False}, {"gap":0.1}, {"original_objective":None},
                       {"verification_errors":["invalid"]}, {"error":"broken"}, {"policy_stats":{"score_failures":1}}):
            with self.subTest(change=change), self.api.open_session() as session, patch.object(
                    self.api, "_run_worker", return_value=dict(self.good,**change)) as worker:
                for _ in range(2):
                    session.solve({"x": 1})
                self.assertEqual(worker.call_count, 2)

    def test_bound_snapshot_survives_later_changes_and_reopen_checks_them(self):
        with self.api.open_session(max_entries=0) as session, patch.object(
                self.api, "_run_worker", return_value=self.good) as worker:
            (self.release / "candidate/model.py").write_text("changed", encoding="utf-8")
            session.solve({"x": 1})
            pinned = worker.call_args.args[0]
            self.assertNotEqual(pinned, self.release)
            self.assertIn("def build_model", (pinned/"candidate/model.py").read_text())
            with self.assertRaisesRegex(ValueError, "checksum"):
                self.api.open_session()
        self.assertFalse(pinned.exists())

    def test_unapproved_family_uses_scip_even_if_a_helper_file_is_injected(self):
        (self.release / "teccl_mesh_exact.py").write_text("raise RuntimeError()", encoding="utf-8")
        with patch.object(self.api, "_run_worker", return_value=self.good) as worker:
            self.assertEqual(self.api.solve_specialized({"x": 2}), self.good)
            with self.api.open_session(use_specialization=True) as session:
                self.assertEqual(session.solve({"x": 2}), self.good)
            self.assertEqual(worker.call_count, 2)

    def test_matching_teccl_release_attaches_verified_exact_solver(self):
        pinned = Path(__file__).resolve().parents[1] / "examples" / "teccl_allgather"
        target = export_bundle(pinned, pinned, self.root / "mesh", {})
        api = _load(target)
        params = {"TopologyParams":{"name":"Mesh","side_length":2,"chunk_size":0.0625},
                  "InstanceParams":{"num_chunks":1,"num_epochs":3}}
        with api.open_session(max_entries=0,use_specialization=True) as session, patch.object(
                api, "_run_worker", return_value=self.good) as worker:
            from jsonschema import ValidationError
            with self.assertRaises(ValidationError):
                session.solve({})
            for _ in range(2):
                self.assertEqual(session.solve(params)["solver_backend"], "teccl_mesh_exact")
            self.assertEqual(session.cache_info()["hits"], 0)
            worker.assert_not_called()
            unsupported = copy.deepcopy(params)
            unsupported["TopologyParams"]["side_length"] = 3
            self.assertEqual(session.solve(unsupported), self.good)
            self.assertEqual(api.solve(params), self.good)
            self.assertEqual(worker.call_count, 2)
        (target / "teccl_mesh_exact.py").write_text("raise RuntimeError()", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checksum"):
            api.solve_specialized(params)

    def test_regenerating_manifest_after_reference_change_disables_family(self):
        pinned = Path(__file__).resolve().parents[1] / "examples" / "teccl_allgather"
        target = export_bundle(pinned, pinned, self.root / "mesh", {})
        api = _load(target)
        model = target / "reference/model.py"
        model.write_bytes(model.read_bytes() + b"\n# changed reference\n")
        manifest_path = target / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["sha256"]["reference/model.py"] = hashlib.sha256(model.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with api.open_session(max_entries=0, use_specialization=True) as session, patch.object(
                api, "_run_worker", return_value=self.good) as worker:
            params = {"TopologyParams":{"name":"Mesh","side_length":2},
                      "InstanceParams":{"num_chunks":1,"num_epochs":3}}
            self.assertEqual(session.solve(params), self.good)
            worker.assert_called_once()

    def test_changed_candidate_disables_family_and_preserves_selection(self):
        pinned = Path(__file__).resolve().parents[1] / "examples" / "teccl_allgather"
        changed = self.root / "candidate"
        shutil.copytree(pinned, changed)
        with (changed / "model.py").open("a", encoding="utf-8") as f:
            f.write("\n# Unreviewed new model version\n")
        target = export_bundle(changed, pinned, self.root / "changed", {})
        self.assertFalse((target / "teccl_mesh_exact.py").exists())
