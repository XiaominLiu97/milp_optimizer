"""Recorded-run visibility checks; no gateway, solver, or subprocess is invoked."""
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from milp_lab.team import default_team

SPEC = importlib.util.spec_from_file_location(
    "milp_lab.studio_run_errors", Path(__file__).resolve().parents[1] / "milp_lab" / "studio.py")
studio_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(studio_module)


class RunVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.studio = studio_module.Studio(self.root)
        self.job_id = "1" * 32
        self.run = self.root / ".studio" / "jobs" / self.job_id / "output" / "run"
        self.workdir = self.run / "workspaces" / "custom-diagnostic" / "diagnostic"
        self.workdir.mkdir(parents=True)
        self.studio.jobs[self.job_id] = {"id": self.job_id, "status": "failed", "error": "Process exited with code 1"}
        self.events = [
            {"kind": "baseline", "name": "train + validation"},
            {"kind": "agent_started", "name": "diagnostic", "node_id": "diagnostic", "role": "diagnostic",
             "model": "deepseek-v4-flash", "workspace": str(self.workdir)},
            {"kind": "agent_failed", "name": "diagnostic", "node_id": "diagnostic",
             "message": "Claude Code agent diagnostic was interrupted or exceeded 180s"},
        ]
        self.write(self.workdir / "context.json", {"agent": {"id": "diagnostic", "model": "deepseek-v4-flash"}})
        self.write(self.workdir / "invocation.json", {"node_id": "diagnostic", "role": "diagnostic", "model": "deepseek-v4-flash"})
        self.write_events()

    def tearDown(self):
        self.studio.close()
        self.temp.cleanup()

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def write_events(self):
        (self.run / "events.jsonl").write_text("\n".join(json.dumps(event) for event in self.events), encoding="utf-8")

    def test_original_timeout_record_includes_agent_model_and_actual_error(self):
        job = self.studio.get_job(self.job_id)
        self.assertEqual(job["failure"]["kind"], "agent_interrupted_or_timeout")
        self.assertEqual(job["failure"]["agent"], "diagnostic")
        self.assertEqual(job["failure"]["model"], "deepseek-v4-flash")
        self.assertIn("180s", job["failure"]["message"])
        self.assertIsNone(job["failure"]["timeout_seconds"])
        self.assertNotIn("response", job["agents"][0])

    def test_structured_call_timeout_exposes_real_budget_and_elapsed_time(self):
        self.write(self.workdir / "call_status.json", {"state": "failed", "timed_out": True,
                   "error_type": "AgentTimeoutError", "elapsed_seconds": 180.12, "timeout_seconds": 180,
                   "model": "deepseek-v4-flash", "max_output_tokens": 4096, "invocation_id": "2" * 32})
        job = self.studio.get_job(self.job_id)
        self.assertEqual(job["failure"]["kind"], "agent_timeout")
        self.assertEqual(job["failure"]["elapsed_seconds"], 180.12)
        self.assertEqual(job["failure"]["timeout_seconds"], 180)
        self.assertEqual(job["agents"][0]["call_status"]["max_output_tokens"], 4096)

    def test_no_upstream_error_cause_inferred_from_generic_failure(self):
        self.events[-1]["message"] = "Agent process exited with code 1"
        self.write_events()
        self.assertEqual(self.studio.get_job(self.job_id)["failure"]["kind"], "agent_error")

    def test_previously_handled_failure_is_not_presented_as_terminal_cause(self):
        self.events.append({"kind": "champion", "name": "later_success"})
        self.write_events()
        self.assertIsNone(self.studio.get_job(self.job_id)["failure"])

    def test_baseline_completed_only_when_both_measurement_files_are_present(self):
        self.assertIsNone(self.studio.get_job(self.job_id)["baseline"])
        row = {"status": "optimal", "error": None, "verification_errors": []}
        self.write(self.run / "measurements" / "baseline-train.json", [row, row])
        self.assertEqual(self.studio.get_job(self.job_id)["baseline"]["state"], "partial")
        self.write(self.run / "measurements" / "baseline-validation.json", [row])
        baseline = self.studio.get_job(self.job_id)["baseline"]
        self.assertEqual(baseline["state"], "completed")
        self.assertEqual(baseline["splits"]["train"]["valid_count"], 2)
        self.write(self.run / "measurements" / "baseline-validation.json", [{"status": "error", "error": "failed"}])
        self.assertEqual(self.studio.get_job(self.job_id)["baseline"]["state"], "failed")

    def test_malformed_optional_call_status_does_not_hide_saved_failure(self):
        self.write(self.workdir / "call_status.json", None)
        self.assertEqual(self.studio.get_job(self.job_id)["failure"]["kind"], "agent_interrupted_or_timeout")

    def test_non_object_event_records_are_ignored(self):
        with (self.run / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("\nnull\n[]\n")
        self.assertEqual(len(self.studio.get_job(self.job_id)["events"]), 3)

    def payload(self, claude):
        project = self.root / "examples" / "fixture"
        project.mkdir(parents=True, exist_ok=True)
        (project / "model.py").write_text("# not executed\n")
        (project / "demo_candidate.py").write_text("# fixture only\n")
        self.write(project / "domain.json", {"type": "object"})
        self.write(project / "instances.json", {split: [{"id": split, "params": {"n": i}}]
                   for i, split in enumerate(("train", "validation", "test"))})
        return {"team": default_team(), "project": str(project), "mode": "demo", "config": {"claude": claude}}

    def test_numeric_output_budget_reaches_backend_validation(self):
        from milp_lab import agents
        with patch.object(agents, "ClaudeBackend", side_effect=RuntimeError("backend validation reached")):
            with self.assertRaisesRegex(RuntimeError, "backend validation reached"):
                self.studio.start(self.payload({"max_output_tokens": 4096}))

    def test_output_budget_does_not_allow_secret_fields_or_secret_values(self):
        for claude in ({"max_output_tokens": "sk-secret"}, {"max_output_tokens": True},
                       {"max_output_tokens": 4096, "api_key": "not-a-real-key"},
                       {"max_output_tokens": 4096, "access_token": "not-a-real-token"},
                       {"other": {"max_output_tokens": 4096}}):
            with self.subTest(claude=claude), self.assertRaises(ValueError):
                self.studio.start(self.payload(claude))

    def test_disconnected_json_response_does_not_retry_error_response(self):
        handler = object.__new__(studio_module.Handler)
        handler._headers = Mock()
        handler.wfile = Mock()
        handler.wfile.write.side_effect = BrokenPipeError()
        handler._json({"ok": True})
        self.assertTrue(handler.close_connection)
        self.assertEqual(handler.wfile.write.call_count, 1)


if __name__ == "__main__":
    unittest.main()
