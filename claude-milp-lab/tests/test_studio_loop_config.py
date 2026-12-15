import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

from milp_lab.studio import Studio, failure_summary, make_server
from milp_lab.storage import read_json, write_json
from milp_lab.team import default_team


class StudioLoopConfigTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project = self.root / "examples" / "small"
        self.project.mkdir(parents=True)
        (self.project / "model.py").write_text("def build_model(params): return None\n")
        (self.project / "demo_candidate.py").write_text("# test fixture\n")
        write_json(self.project / "domain.json", {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]})
        write_json(self.project / "instances.json", {
            split: [{"id": split, "params": {"n": index}}]
            for index, split in enumerate(("train", "validation", "test"))})
        self.server = make_server(self.root, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temporary.cleanup()

    def request(self, method, path, payload=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        values = {"Content-Type": "application/json", "X-Studio-Token": self.server.studio.token}
        values.update(headers or {})
        connection.request(method, path, body=json.dumps(payload).encode() if payload is not None else None, headers=values)
        response = connection.getresponse()
        result = json.loads(response.read())
        status = response.status
        connection.close()
        return status, result

    def queued_job(self):
        payload = {"team": default_team(), "project": str(self.project), "mode": "demo"}
        with patch.object(self.server.studio, "_run"):
            status, job = self.request("POST", "/api/runs", payload)
        self.assertEqual(status, 202, job)
        return job

    def run_artifacts(self, job):
        run = self.root / ".studio" / "jobs" / job["id"] / "output" / "fixture"
        run.mkdir(parents=True)
        return run

    def test_save_settings_persists_without_launch_or_credentials(self):
        config = {"rounds": 7, "no_improvement_patience": 2,
                  "claude": {"max_output_tokens": 4096, "timeout_seconds": 90}}
        with patch("milp_lab.studio.subprocess.Popen") as popen, patch("milp_lab.studio.find_claude") as find:
            status, saved = self.request("POST", "/api/config", {"config": config})
        self.assertEqual(status, 200, saved)
        popen.assert_not_called()
        find.assert_not_called()
        self.assertEqual(saved["config"]["rounds"], 7)
        self.assertEqual(saved["config"]["no_improvement_patience"], 2)
        self.assertEqual(list((self.root / ".studio" / "jobs").iterdir()), [])
        reloaded = Studio(self.root)
        try:
            self.assertEqual(reloaded.config["rounds"], 7)
            self.assertEqual(reloaded.config["no_improvement_patience"], 2)
        finally:
            reloaded.close()

    def test_invalid_settings_never_replace_saved_config(self):
        self.request("POST", "/api/config", {"config": {"rounds": 4}})
        path = self.root / ".studio" / "config.json"
        before = path.read_bytes()
        invalid = [[], {"rounds": 0}, {"rounds": True}, {"no_improvement_patience": -1},
                   {"claude": {"timeout_seconds": 0}}, {"claude": {"max_output_tokens": False}}]
        for key in ("api_key", "apiKey", "accessToken", "Authorization"):
            invalid.append({"claude": {"nested": [{key: "never-write-this-secret"}]}})
        for config in invalid:
            with self.subTest(config=config):
                status, result = self.request("POST", "/api/config", {"config": config})
                self.assertEqual(status, 400, result)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(self.server.studio.config["rounds"], 4)
        status, _ = self.request("POST", "/api/config", {"config": {}, "unexpected": True})
        self.assertEqual(status, 400)
        self.assertEqual(path.read_bytes(), before)

    def test_config_endpoint_retains_csrf_and_origin_checks(self):
        for headers in ({"X-Studio-Token": "wrong"}, {"Origin": "http://evil.test"}, {"Host": "evil.test"}):
            status, _ = self.request("POST", "/api/config", {"config": {"rounds": 5}}, headers)
            self.assertEqual(status, 403)
        self.assertFalse((self.root / ".studio" / "config.json").exists())

    def test_demo_snapshot_is_effective_config_but_saved_live_rounds_survive(self):
        self.request("POST", "/api/config", {"config": {"rounds": 7, "no_improvement_patience": 2}})
        job = self.queued_job()
        self.assertEqual(job["config"]["rounds"], 1)
        self.assertEqual(job["rounds"], {})
        snapshot = self.root / ".studio" / "jobs" / job["id"] / "config.json"
        before = snapshot.read_bytes()
        self.assertEqual(read_json(self.root / ".studio" / "config.json")["rounds"], 7)
        status, detail = self.request("GET", f"/api/runs/{job['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["config"]["rounds"], 1)
        self.assertEqual(detail["rounds"], {})
        self.request("POST", "/api/config", {"config": {"rounds": 12}})
        self.assertEqual(snapshot.read_bytes(), before)
        self.assertEqual(self.server.studio.get_job(job["id"])["config"]["rounds"], 1)

    def test_rounds_envelope_survives_and_partial_write_does_not_break_polling(self):
        job = self.queued_job()
        run = self.run_artifacts(job)
        envelope = {"rounds_requested": 7, "rounds_completed": 2, "stop_reason": "running", "rounds": [
            {"round_id": 1, "state": "completed", "champion_before": "baseline", "champion_after": "r1-formulation", "improved": True},
            {"round_id": 2, "state": "completed", "champion_before": "r1-formulation", "champion_after": "r1-formulation", "improved": False}]}
        write_json(run / "rounds.json", envelope)
        status, detail = self.request("GET", f"/api/runs/{job['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["rounds"], envelope)
        (run / "rounds.json").write_text('{"rounds":')
        status, detail = self.request("GET", f"/api/runs/{job['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["rounds"], {})

    def test_polling_omits_heavy_context_but_selected_invocation_remains_readable(self):
        job = self.queued_job()
        run = self.run_artifacts(job)
        expected_context = {"sources": {"model.py": "x" * 5000}}
        for index in range(3):
            directory = run / "workspaces" / "formulation" / f"r{index + 1}-formulation"
            write_json(directory / "context.json", expected_context)
            write_json(directory / "invocation.json", {"role": "formulation", "model": "test-model"})
            write_json(directory / "call_status.json", {"error_type": "AgentTimeoutError", "timed_out": True})
        events = [{"kind": "agent_started", "node_id": "formulation", "name": "r3-formulation",
                   "workspace": str(run / "workspaces" / "formulation" / "r3-formulation")},
                  {"kind": "agent_failed", "node_id": "formulation", "name": "r3-formulation", "message": "timeout"}]
        (run / "events.jsonl").write_text("\n".join(json.dumps(row) for row in events))
        self.server.studio.jobs[job["id"]]["status"] = "failed"
        with patch("milp_lab.studio.AGENT_DETAIL_BUDGET", 6000):
            detail = self.server.studio.get_job(job["id"])
        self.assertEqual(detail["agents_meta"]["details_omitted"], 2)
        self.assertEqual(detail["agents"][-1]["details_omitted"], ["context"])
        self.assertEqual(detail["failure"]["kind"], "agent_timeout")
        invocation_id = quote(detail["agents"][-1]["id"], safe="")
        status, selected = self.request("GET", f"/api/runs/{job['id']}/agents/{invocation_id}")
        self.assertEqual(status, 200, selected)
        self.assertEqual(selected["context"], expected_context)
        self.assertEqual(selected["details_omitted"], [])
        for name in ("..%2F..%2Foutside", "%2Fabsolute", "formulation%5C..%5Coutside"):
            status, _ = self.request("GET", f"/api/runs/{job['id']}/agents/{name}")
            self.assertEqual(status, 400)
        status, _ = self.request("GET", f"/api/runs/{job['id']}/agents/{invocation_id}", headers={"Host": "evil.test"})
        self.assertEqual(status, 403)

    def test_more_than_one_hundred_invocations_and_visible_record_limit(self):
        job = self.queued_job()
        run = self.run_artifacts(job)
        for index in range(105):
            write_json(run / "workspaces" / "node" / f"invocation-{index:03}" / "context.json", {})
        detail = self.server.studio.get_job(job["id"])
        self.assertEqual(len(detail["agents"]), 105)
        self.assertFalse(detail["agents_meta"]["truncated"])
        with patch("milp_lab.studio.MAX_AGENTS", 5):
            detail = self.server.studio.get_job(job["id"])
        self.assertEqual(detail["agents_meta"]["total"], 105)
        self.assertEqual(detail["agents_meta"]["returned"], 5)
        self.assertTrue(detail["agents_meta"]["truncated"])
        status, selected = self.request("GET", f"/api/runs/{job['id']}/agents/node%2Finvocation-104")
        self.assertEqual(status, 200, selected)
        self.assertEqual(selected["id"], "node/invocation-104")

    def test_large_selected_context_is_readable_with_a_two_mb_cap(self):
        job = self.queued_job()
        run = self.run_artifacts(job)
        directory = run / "workspaces" / "verifier" / "r2-verifier"
        context = {"sources": {"model.py": "x" * 400_000}}
        write_json(directory / "context.json", context)
        write_json(directory / "invocation.json", {"role": "verifier"})
        detail = self.server.studio.get_job(job["id"])
        self.assertNotIn("context", detail["agents"][0])
        self.assertEqual(detail["agents"][0]["details_omitted"], ["context"])
        endpoint = f"/api/runs/{job['id']}/agents/verifier%2Fr2-verifier"
        status, selected = self.request("GET", endpoint)
        self.assertEqual(status, 200, selected)
        self.assertEqual(selected["context"], context)
        self.assertEqual(selected["details_omitted"], [])
        write_json(directory / "context.json", {"large": "x" * 2_000_000})
        status, selected = self.request("GET", endpoint)
        self.assertEqual(status, 200, selected)
        self.assertNotIn("context", selected)
        self.assertEqual(selected["details_omitted"], ["context"])


class DiagnosticRoundFailureTests(unittest.TestCase):
    def recorded_failure(self):
        events = [
            {"kind": "agent_started", "node_id": "inspect", "name": "r2-diagnostic", "role": "diagnostic",
             "workspace": "/run/workspaces/inspect/r2-diagnostic", "model": "test-model"},
            {"kind": "agent_failed", "node_id": "inspect", "name": "r2-diagnostic", "message": "request timed out"},
            {"kind": "round_failed", "round_id": 2, "state": "failed", "error": "request timed out"}]
        agents = [{"id": "inspect/r2-diagnostic", "call_status": {
            "timed_out": True, "error_type": "AgentTimeoutError", "timeout_seconds": 90, "elapsed_seconds": 91}}]
        return events, agents

    def test_terminal_failed_round_preserves_diagnostic_timeout_details(self):
        events, agents = self.recorded_failure()
        result = failure_summary(events, agents)
        self.assertEqual(result["kind"], "agent_timeout")
        self.assertEqual(result["role"], "diagnostic")
        self.assertEqual(result["agent"], "r2-diagnostic")
        self.assertEqual(result["model"], "test-model")
        self.assertEqual(result["timeout_seconds"], 90)

    def test_round_failure_must_match_diagnostic_identity_and_error(self):
        for field, value in (("round_id", 3), ("error", "different failure")):
            events, agents = self.recorded_failure()
            events[-1][field] = value
            self.assertIsNone(failure_summary(events, agents))
        events, agents = self.recorded_failure()
        events[0]["role"] = "formulation"
        self.assertIsNone(failure_summary(events, agents))
        events, agents = self.recorded_failure()
        for event in events[:2]:
            event["name"] = "r2-formulation"
        self.assertIsNone(failure_summary(events, agents))

    def test_handled_agent_failure_does_not_become_terminal_round_error(self):
        events, agents = self.recorded_failure()
        events[-1] = {"kind": "round_completed", "round_id": 2, "state": "completed"}
        self.assertIsNone(failure_summary(events, agents))
        events[-1] = {"kind": "round_failed", "round_id": 2, "error": "request timed out"}
        events.insert(-1, {"kind": "agent_failed", "node_id": "tuning", "name": "r2-tuning", "message": "request timed out"})
        self.assertIsNone(failure_summary(events, agents))


if __name__ == "__main__":
    unittest.main()
