from pathlib import Path
import tempfile
import unittest

from milp_lab.studio import Studio
from milp_lab.storage import write_json


class StudioEvolutionTests(unittest.TestCase):
    def test_large_evidence_is_compacted_without_losing_live_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp))
            job_id = "1" * 32
            run = Path(tmp) / ".studio" / "jobs" / job_id / "output" / "run"
            studio.jobs[job_id] = {"id": job_id, "status": "running"}
            write_json(run / "evolution" / "r1-tuning" / "evolution.json", {
                "name": "r1-tuning", "status": "running", "state": "benchmarking", "generation": 2,
                "events": [{"name": "candidate", "status": "measured", "fitness": 0.2,
                            "measurements": [{"details": "x" * 200_000}]}]})
            value = studio.get_job(job_id)["evolution"][0]
            self.assertEqual(value["state"], "benchmarking")
            self.assertEqual(value["events"][0]["fitness"], 0.2)
            self.assertNotIn("measurements", value["events"][0])

    def test_oversized_trace_leaves_explicit_artifact_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp))
            job_id = "2" * 32
            run = Path(tmp) / ".studio" / "jobs" / job_id / "output" / "run"
            studio.jobs[job_id] = {"id": job_id, "status": "completed"}
            path = run / "evolution" / "r1-tuning" / "evolution.json"
            write_json(path, {"oversized": "x" * 2_000_001})
            value = studio.get_job(job_id)["evolution"][0]
            self.assertTrue(value["details_omitted"])
            self.assertEqual(value["artifact_path"], str(path))
