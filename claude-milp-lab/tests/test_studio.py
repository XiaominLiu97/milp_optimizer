from copy import deepcopy
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from milp_lab.studio import Studio, linux_descendants, make_server, terminate_process_tree
from milp_lab.team import default_team


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "examples" / "small"
        self.project.mkdir(parents=True)
        (self.project / "model.py").write_text("def build_model(params):\n    raise RuntimeError('not executed in HTTP test')\n")
        (self.project / "demo_candidate.py").write_text("# Fixed demo proposal fixture; HTTP tests mock execution.\n")
        (self.project / "domain.json").write_text(json.dumps({"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"], "additionalProperties": False}))
        (self.project / "instances.json").write_text(json.dumps({split: [{"id": split, "params": {"x": index}}]
                                                                  for index, split in enumerate(("train", "validation", "test"))}))
        self.server = make_server(self.root, 0)
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.port = self.server.server_address[1]
        self.token = self.server.studio.token

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, method, path, payload=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        values = {"Content-Type": "application/json", "X-Studio-Token": self.token}
        values.update(headers or {})
        body = json.dumps(payload).encode() if payload is not None else None
        connection.request(method, path, body=body, headers=values)
        response = connection.getresponse()
        raw = response.read()
        data = json.loads(raw) if "application/json" in response.getheader("Content-Type", "") else raw
        status = response.status
        connection.close()
        return status, data

    def payload(self):
        return {"team": default_team(), "project": str(self.project), "mode": "demo",
                "config": {"rounds": 1, "time_limit": 1, "seeds": [0]}}

    def wait_job(self, job_id):
        for _ in range(100):
            job = self.server.studio.get_job(job_id)
            if job["status"] not in {"running", "queued"}:
                return job
            time.sleep(.02)
        self.fail("job did not finish")

    def test_state_and_saved_team_revision(self):
        status, state = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(state["token"], self.token)
        self.assertEqual(state["project"], str(self.project))
        team = state["team"]
        team["name"] = "edited team"
        status, saved = self.request("POST", "/api/team", {"team": team})
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved["revision"], 1)
        reloaded = Studio(self.root)
        self.assertEqual(reloaded.team["name"], "edited team")
        reloaded.close()

    def test_stale_token_rejected_before_operation_and_refreshed_request_executes_once(self):
        self.server.studio.token = 'new-server-token'
        with patch.object(self.server.studio, 'save_team', return_value={'saved': True}) as save:
            status, data = self.request('POST', '/api/team', {'team': default_team()})
            self.assertEqual(status, 403)
            self.assertEqual(data['error'], 'Missing or invalid Studio token; refresh this page')
            save.assert_not_called()
            status, state = self.request('GET', '/api/state')
            self.assertEqual(status, 200)
            status, data = self.request('POST', '/api/team', {'team': default_team()},
                                        headers={'X-Studio-Token': state['token']})
            self.assertEqual(status, 200, data)
            save.assert_called_once()

    def test_csrf_origin_and_dns_rebinding_rejected(self):
        for headers in ({"X-Studio-Token": "wrong"}, {"Origin": "http://evil.test"}, {"Host": "evil.test"}):
            status, _ = self.request("POST", "/api/team", {"team": default_team()}, headers)
            self.assertEqual(status, 403)
        status, _ = self.request("GET", "/api/state", headers={"Host": "evil.test"})
        self.assertEqual(status, 403)

    def test_project_and_static_traversal_rejected(self):
        payload = self.payload()
        payload["project"] = str(self.root.parent)
        status, data = self.request("POST", "/api/runs", payload)
        self.assertEqual(status, 400, data)
        status, _ = self.request("GET", "/%2e%2e/studio.py")
        self.assertEqual(status, 403)
        status, _ = self.request("GET", "/api/runs/../../outside")
        self.assertEqual(status, 400)

    def test_preview_routes_actual_context(self):
        payload = {"team": default_team(), "node_id": "formulation", "project": str(self.project)}
        status, data = self.request("POST", "/api/preview", payload)
        self.assertEqual(status, 200, data)
        self.assertIn("model.py", json.dumps(data))

    def test_fake_job_snapshots_and_artifacts(self):
        def command(job, directory):
            # Exercise process lifecycle and artifact parsing without solver/LLM.
            code = ("import json,pathlib; p=pathlib.Path(" + repr(str(directory / "output" / "fake")) + "); p.mkdir(parents=True); "
                    "(p/'release.json').write_text(json.dumps({'improved':False})); "
                    "(p/'events.jsonl').write_text(json.dumps({'kind':'complete'})+'\\n'); "
                    "print('fixture job completed',flush=True)")
            return [sys.executable, "-c", code]
        with patch.object(self.server.studio, "_command", side_effect=command):
            status, job = self.request("POST", "/api/runs", self.payload())
            self.assertEqual(status, 202, job)
            finished = self.wait_job(job["id"])
        self.assertEqual(finished["status"], "completed", finished)
        self.assertIn("fixture job completed", finished["logs"])
        self.assertEqual(finished["release"], {"improved": False})
        self.assertEqual(finished["events"][0]["kind"], "complete")
        snapshot = self.root / ".studio" / "jobs" / job["id"] / "team.json"
        before = snapshot.read_text()
        changed = default_team()
        changed["name"] = "another team"
        self.request("POST", "/api/team", {"team": changed})
        self.assertEqual(snapshot.read_text(), before)

    def test_live_without_credentials_never_launches(self):
        payload = self.payload()
        payload["mode"] = "live"
        with patch.dict(os.environ, {}, clear=True), patch("milp_lab.studio.find_claude", return_value=sys.executable), patch("milp_lab.studio.subprocess.Popen") as popen:
            status, data = self.request("POST", "/api/runs", payload)
        self.assertEqual(status, 400, data)
        self.assertIn("credentials", data["error"])
        popen.assert_not_called()

    def test_config_secrets_rejected_before_snapshot(self):
        for key in ("api_key", "apiKey", "accessToken", "Authorization"):
            payload = self.payload()
            payload["config"]["claude"] = {key: "should-not-be-written"}
            status, _ = self.request("POST", "/api/runs", payload)
            self.assertEqual(status, 400)
        self.assertEqual(list((self.root / ".studio" / "jobs").iterdir()), [])

    def test_stop_job_and_reject_overlapping_benchmarks(self):
        with patch.object(self.server.studio, "_command", return_value=[sys.executable, "-c", "import time; time.sleep(60)"]):
            status, job = self.request("POST", "/api/runs", self.payload())
            self.assertEqual(status, 202)
            status, _ = self.request("POST", "/api/runs", self.payload())
            self.assertEqual(status, 400)
            status, stopped = self.request("POST", f"/api/runs/{job['id']}/stop", {})
            self.assertEqual(status, 200, stopped)
            self.assertEqual(stopped["status"], "stopped")

    def test_restart_marks_stale_records(self):
        job_id = "a" * 32
        folder = self.root / ".studio" / "jobs" / job_id
        folder.mkdir()
        (folder / "job.json").write_text(json.dumps({"id": job_id, "status": "running", "created_at": "2026-01-01"}))
        reloaded = Studio(self.root)
        self.assertEqual(reloaded.jobs[job_id]["status"], "failed")
        self.assertIn("stale", reloaded.jobs[job_id]["error"])
        reloaded.close()


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux /proc process tree test")
class CancellationTests(unittest.TestCase):
    def test_stop_kills_descendant_in_separate_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            pid_file = Path(temporary) / "child.pid"
            code = ("import subprocess,sys,time,pathlib; "
                    "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],start_new_session=True); "
                    f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid)); time.sleep(60)")
            process = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
            try:
                for _ in range(100):
                    if pid_file.exists():
                        break
                    time.sleep(.01)
                child = int(pid_file.read_text())
                self.assertIn(child, linux_descendants(process.pid))
                terminate_process_tree(process)
                process.wait(timeout=5)
                for _ in range(100):
                    stat_file = Path("/proc") / str(child) / "stat"
                    if not stat_file.exists() or ") Z " in stat_file.read_text():
                        break
                    time.sleep(.01)
                else:
                    self.fail("Separate-session child survived cancellation")
            finally:
                if process.poll() is None:
                    terminate_process_tree(process)
                    process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
