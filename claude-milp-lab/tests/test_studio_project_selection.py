"""Focused tests; load the adjacent staged Studio without editing the main checkout."""
import http.client
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import milp_lab


STUDIO_PATH = Path(__file__).resolve().parents[1] / "milp_lab" / "studio.py"
SPEC = importlib.util.spec_from_file_location("milp_lab.studio_project_selection", STUDIO_PATH)
studio_module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = studio_module
SPEC.loader.exec_module(studio_module)


class ProjectSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "workspace"
        self.root.mkdir()
        self.facility = self.make_project("facility")
        self.allgather = self.make_project("teccl_allgather")
        self.server = studio_module.make_server(self.root, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def make_project(self, name):
        project = self.root / "examples" / name
        project.mkdir(parents=True)
        (project / "model.py").write_text("def build_model(params):\n    raise RuntimeError('never execute in selection test')\n", encoding="utf-8")
        (project / "domain.json").write_text('{"type":"object"}', encoding="utf-8")
        (project / "instances.json").write_text(json.dumps({split: [{"id": split, "params": {"n": index}}]
            for index, split in enumerate(("train", "validation", "test"))}), encoding="utf-8")
        return project

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary.cleanup()

    def request(self, method, endpoint, payload=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        values = {"Content-Type": "application/json", "X-Studio-Token": self.server.studio.token}
        values.update(headers or {})
        connection.request(method, endpoint, body=json.dumps(payload) if payload is not None else None, headers=values)
        response = connection.getresponse()
        status, data = response.status, json.loads(response.read())
        connection.close()
        return status, data

    def test_default_prefers_allgather_without_writing_preference(self):
        status, state = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["project"], str(self.allgather.resolve()))
        self.assertEqual(state["config"]["claude"]["model"], "milp-agent")
        self.assertFalse((self.root / ".studio" / "project.json").exists())

    def test_project_selection_persists_relative_path_without_running(self):
        status, data = self.request("POST", "/api/project", {"project": str(self.facility)})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["project"], str(self.facility.resolve()))
        saved = json.loads((self.root / ".studio" / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, {"project": "examples/facility"})
        self.assertFalse(self.server.studio.jobs)
        restarted = studio_module.Studio(self.root)
        try:
            self.assertEqual(restarted.state()["project"], str(self.facility.resolve()))
        finally:
            restarted.close()

    def test_relative_path_selection_is_supported(self):
        status, data = self.request("POST", "/api/project", {"project": "examples/facility"})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["project"], str(self.facility.resolve()))

    def test_selection_endpoint_enforces_csrf_origin_and_shape(self):
        for headers in ({"X-Studio-Token": "wrong"}, {"Origin": "http://other.test"}, {"Host": "other.test"}):
            with self.subTest(headers=headers):
                status, _ = self.request("POST", "/api/project", {"project": str(self.facility)}, headers)
                self.assertEqual(status, 403)
        status, _ = self.request("POST", "/api/project", {"project": str(self.facility), "extra": "not persisted"})
        self.assertEqual(status, 400)
        self.assertFalse((self.root / ".studio" / "project.json").exists())

    def test_outside_and_missing_projects_do_not_replace_selection(self):
        self.server.studio.select_project(str(self.facility))
        before = (self.root / ".studio" / "project.json").read_text(encoding="utf-8")
        for value in (str(self.root.parent), "../outside", "examples/missing", ""):
            with self.subTest(value=value):
                status, data = self.request("POST", "/api/project", {"project": value})
                self.assertEqual(status, 400, data)
        self.assertEqual((self.root / ".studio" / "project.json").read_text(encoding="utf-8"), before)

    def test_invalid_saved_selection_falls_back_to_allgather(self):
        record = self.root / ".studio" / "project.json"
        for content in ('{"project":"../outside"}', '{"project":"examples/missing"}', 'not json', '[]'):
            with self.subTest(content=content):
                record.write_text(content, encoding="utf-8")
                restarted = studio_module.Studio(self.root)
                try:
                    self.assertEqual(restarted.state()["project"], str(self.allgather.resolve()))
                finally:
                    restarted.close()

    def test_invalidated_selected_project_falls_back(self):
        self.server.studio.select_project(str(self.facility))
        (self.facility / "model.py").unlink()
        self.assertEqual(self.server.studio.state()["project"], str(self.allgather.resolve()))

    def test_symlink_preference_cannot_overwrite_outside_file(self):
        outside = self.root.parent / "outside.json"
        outside.write_text('{"project":"examples/facility"}', encoding="utf-8")
        target = self.root / ".studio" / "project.json"
        try:
            target.symlink_to(outside)
        except OSError:
            self.skipTest("Symlink creation not permitted")
        status, _ = self.request("POST", "/api/project", {"project": str(self.facility)})
        self.assertEqual(status, 400)
        self.assertEqual(outside.read_text(encoding="utf-8"), '{"project":"examples/facility"}')
        restarted = studio_module.Studio(self.root)
        try:
            self.assertEqual(restarted.state()["project"], str(self.allgather.resolve()))
        finally:
            restarted.close()

    def test_model_list_exposes_only_validated_discovered_ids(self):
        local = self.root / ".local"
        local.mkdir()
        (local / "gateway-profile.json").write_text(json.dumps({
            "models": ["vendor/model-v1", "other_model:latest", "vendor/model-v1", "bad\nmodel", "", 1],
            "unrelated_private_field": "must-not-be-exposed",
        }), encoding="utf-8")
        status, state = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["models"], ["vendor/model-v1", "other_model:latest"])
        self.assertNotIn("must-not-be-exposed", json.dumps(state))

    def test_missing_or_malformed_model_profile_uses_alias(self):
        self.assertEqual(self.server.studio.models(), ["milp-agent"])
        local = self.root / ".local"
        local.mkdir()
        for content in ('bad json', '{"models":"not-array"}', '{"models":[]}'):
            (local / "gateway-profile.json").write_text(content, encoding="utf-8")
            self.assertEqual(self.server.studio.models(), ["milp-agent"])

    def test_preview_forwards_validated_model_config(self):
        from milp_lab.team import default_team
        payload = {"team": default_team(), "node_id": "formulation", "project": str(self.allgather),
                   "config": {"claude": {"model": "configured/default"}}}
        with patch("milp_lab.team.preview_node", return_value={"model": "configured/default"}) as preview:
            status, data = self.request("POST", "/api/preview", payload)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["model"], "configured/default")
        self.assertEqual(preview.call_args.kwargs["config"]["claude"]["model"], "configured/default")
        self.assertIn("gap_limit", preview.call_args.kwargs["config"])

    def test_model_profile_outside_workspace_is_not_loaded(self):
        outside = self.root.parent / "outside-local"
        outside.mkdir()
        (outside / "gateway-profile.json").write_text('{"models":["outside-model"]}', encoding="utf-8")
        try:
            (self.root / ".local").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation not permitted")
        self.assertEqual(self.server.studio.models(), ["milp-agent"])

    def test_demo_without_fixture_rejected_before_any_process_or_snapshot(self):
        from milp_lab.team import default_team
        payload = {"project": str(self.allgather), "team": default_team(), "mode": "demo", "config": {}}
        with patch.object(studio_module.subprocess, "Popen") as process:
            status, data = self.request("POST", "/api/runs", payload)
        self.assertEqual(status, 400, data)
        self.assertIn("没有 Demo", data["error"])
        self.assertIn("Live", data["error"])
        process.assert_not_called()
        self.assertFalse(self.server.studio.jobs)
        self.assertEqual(list(self.server.studio.jobs_dir.iterdir()), [])

    def test_projects_report_real_demo_availability(self):
        (self.facility / "demo_candidate.py").write_text("# fixed proposal fixture", encoding="utf-8")
        available = {item["label"]: item["demo_available"] for item in self.server.studio.projects()}
        self.assertEqual(available, {"facility": True, "teccl_allgather": False})
        nested = self.allgather / "demo_candidate"
        nested.mkdir()
        (nested / "model.py").write_text("# nested fixture", encoding="utf-8")
        self.assertTrue(self.server.studio.demo_available(self.allgather))


if __name__ == "__main__":
    unittest.main()
