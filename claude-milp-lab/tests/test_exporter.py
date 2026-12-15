import hashlib
import importlib.metadata
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from milp_lab.exporter import export_bundle


def have_scip():
    try:
        import pyscipopt  # noqa: F401
        return True
    except ImportError:
        return False


def load_solve(path):
    spec = importlib.util.spec_from_file_location("test_exported_solver", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ExporterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.reference = self.root / "reference"
        self.reference.mkdir()
        (self.reference / "model.py").write_text(
            "from pyscipopt import Model\n"
            "def build_model(params):\n"
            "    m = Model()\n"
            "    x = m.addVar(name='x', vtype='B')\n"
            "    m.addCons(x == 1)\n"
            "    m.setObjective(params['cost'] * x, 'minimize')\n"
            "    return m\n", encoding="utf-8")
        (self.reference / "domain.json").write_text(json.dumps({
            "type": "object", "required": ["cost"], "additionalProperties": False,
            "properties": {"cost": {"type": "number", "minimum": 0}},
        }), encoding="utf-8")
        (self.reference / "settings.json").write_text("{}", encoding="utf-8")
        (self.reference / ".env").write_text("DO_NOT_EXPORT=this-is-private", encoding="utf-8")
        self.destination = self.root / "release"

    def tearDown(self):
        self.temp.cleanup()

    def export(self, metadata=None):
        return export_bundle(self.reference, self.reference, self.destination,
                             metadata or {"test_passed": True})

    def test_export_has_checksums_and_no_private_files(self):
        result = self.export()
        self.assertEqual(result, self.destination)
        self.assertFalse((result / "reference" / ".env").exists())
        manifest = json.loads((result / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("not a parameter-domain equivalence certificate", manifest["verification_scope"])
        for name, digest in manifest["sha256"].items():
            self.assertEqual(hashlib.sha256((result / name).read_bytes()).hexdigest(), digest)
        compile((result / "solve.py").read_text(encoding="utf-8"), "solve.py", "exec")
        self.assertNotIn("milp_lab", (result / "solve.py").read_text(encoding="utf-8"))

    def test_existing_release_never_overwritten(self):
        self.destination.mkdir()
        marker = self.destination / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            self.export()
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_metadata_credentials_rejected(self):
        with self.assertRaises(ValueError):
            self.export({"details": {"api_key": "not-a-real-key"}})
        self.assertFalse(self.destination.exists())

    def test_invalid_source_does_not_leave_partial_release(self):
        (self.reference / "model.py").write_text("not valid python :::", encoding="utf-8")
        with self.assertRaises(SyntaxError):
            self.export()
        self.assertFalse(self.destination.exists())
        self.assertFalse(list(self.root.glob(".release.build-*")))

    def test_symlink_model_rejected(self):
        outside = self.root / "outside.py"
        outside.write_text("print('do not import')", encoding="utf-8")
        model = self.reference / "model.py"
        model.unlink()
        try:
            model.symlink_to(outside)
        except OSError:
            self.skipTest("Host does not allow symlink creation")
        with self.assertRaises(ValueError):
            self.export()
        self.assertFalse(self.destination.exists())

    def test_modified_bundle_rejected_before_execution(self):
        self.export()
        entry = load_solve(self.destination / "solve.py")
        (self.destination / "candidate" / "model.py").write_text("raise RuntimeError()", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checksum"):
            entry.solve({"cost": 1})

    def test_domain_and_time_limit_rejected_before_execution(self):
        from jsonschema import ValidationError
        self.export()
        entry = load_solve(self.destination / "solve.py")
        with self.assertRaises(ValidationError):
            entry.solve({"cost": -1})
        with self.assertRaises(ValueError):
            entry.solve({"cost": float("nan")})
        for limit in (0, -1, float("inf"), True):
            with self.assertRaises(ValueError):
                entry.solve({"cost": 1}, time_limit=limit)

    def test_export_preserves_gap_and_first_benchmark_seed_in_worker_request(self):
        self.export({"config": {"gap_limit": 0.01, "seeds": [7, 19]}})
        entry = load_solve(self.destination / "solve.py")
        captured = {}

        def fake_worker(command, **kwargs):
            captured.update(json.loads(Path(command[-2]).read_text(encoding="utf-8")))
            Path(command[-1]).write_text(json.dumps({"status": "gaplimit", "feasible": True}), encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with patch.object(entry.subprocess, "run", side_effect=fake_worker):
            result = entry.solve({"cost": 2}, time_limit=12)
        self.assertEqual(captured["gap_limit"], 0.01)
        self.assertEqual(captured["seed"], 7)
        self.assertEqual(captured["time_limit"], 12)
        self.assertEqual(result["status"], "gaplimit")

    def test_invalid_production_policy_rejected(self):
        for config in ({"gap_limit": -1}, {"gap_limit": True}, {"gap_limit": "0.01"},
                       {"seeds": []}, {"seeds": [-1]}, {"seeds": [True]}, {"seeds": [2147483648]}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.export({"config": config})
        self.assertFalse(self.destination.exists())

    def test_installed_package_versions_are_pinned_and_recorded(self):
        self.export()
        requirements = (self.destination / "requirements.txt").read_text(encoding="utf-8")
        manifest = json.loads((self.destination / "manifest.json").read_text(encoding="utf-8"))
        for package in ("pyscipopt", "jsonschema"):
            try:
                version = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                self.assertIn(package, manifest["runtime"]["unpinned_packages"])
                continue
            self.assertIn(f"{package}=={version}", requirements)
            self.assertEqual(manifest["runtime"]["packages"][package], version)
        self.assertTrue(manifest["runtime"]["python"])
        if have_scip():
            self.assertRegex(manifest["runtime"]["scip"], r"^\d+\.\d+\.\d+$")

    @unittest.skipUnless(have_scip(), "PySCIPOpt native library is not available")
    def test_exported_package_solves_with_real_scip(self):
        self.export()
        entry = load_solve(self.destination / "solve.py")
        result = entry.solve({"cost": 2.5}, time_limit=5)
        self.assertEqual(result["status"], "optimal", result)
        self.assertTrue(result["feasible"], result)
        self.assertAlmostEqual(result["objective"], 2.5)
        self.assertEqual(result["mapped_solution"], {"x": 1.0})


if __name__ == "__main__":
    unittest.main()
