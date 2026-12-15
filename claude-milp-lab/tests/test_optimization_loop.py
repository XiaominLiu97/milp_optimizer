import copy
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.orchestrator import DEFAULTS, feedback_history, optimize, validate_config
from milp_lab.storage import read_json, write_json
from milp_lab.team import default_team


def result(files=None, approve=True, summary="fixture"):
    return {"summary": summary, "files": files or [], "assumptions": [], "risks": [], "approve": approve}


class Backend:
    def __init__(self, action, timeline):
        self.action, self.timeline, self.calls = action, timeline, []

    def call(self, role, context, workdir):
        match = re.match(r"r(\d+)-", workdir.name)
        round_id = int(match.group(1)) if match else 0
        self.timeline.append(("agent", role, round_id))
        self.calls.append((role, round_id, copy.deepcopy(context)))
        return self.action(role, round_id, context)


class OptimizationLoopTests(unittest.TestCase):
    def project(self, root):
        project = root / "input"
        project.mkdir()
        (project / "model.py").write_text("def build_model(params): return None\n# cost=10\n")
        write_json(project / "domain.json", {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]})
        write_json(project / "instances.json", {split: [{"id": split, "params": {"n": index}}]
                   for index, split in enumerate(("train", "validation", "test"), 1)})
        return project

    def team(self, inherit=False):
        team = default_team()
        team["nodes"][2]["tuning_mode"] = "parameters"
        for node in team["nodes"]:
            if node["role"] == "heuristic":
                node["enabled"] = False
            if node["role"] == "verifier":
                node["depends_on"] = ["formulation", "tuning"]
            if inherit and node["role"] == "tuning":
                node["base_from"] = "formulation"
                node["depends_on"] = ["formulation"]
        return team

    def execute(self, root, action, rounds=3, patience=0, inherit=False, fail_holdout=False):
        timeline = []
        backend = Backend(action, timeline)

        def measured(candidate, reference, params, **kwargs):
            timeline.append(("solve", Path(candidate).name, params["n"]))
            model = (Path(candidate) / "model.py").read_text()
            cost = float(re.search(r"# cost=(\d+)", model).group(1))
            if (Path(candidate) / "settings.json").exists():
                cost = 2
            mismatch = fail_holdout and params["n"] == 3 and Path(candidate) != Path(reference)
            return {"status": "optimal", "objective": 11 if mismatch else 10, "objective_sense": "minimize",
                    "feasible": True, "verification_errors": [], "gap": 0, "wall_time": cost}

        config = {**DEFAULTS, "rounds": rounds, "no_improvement_patience": patience, "seeds": [0]}
        with patch("milp_lab.runner.run_instance", side_effect=measured), patch("milp_lab.exporter.export_bundle") as export:
            run = optimize(self.project(root), config, root / "runs", backend=backend, team=self.team(inherit))
        return run, backend, timeline, export

    def test_rounds_receive_winning_champion_and_feedback_before_single_holdout(self):
        def action(role, round_id, context):
            if role == "formulation" and round_id <= 2:
                return result([{"path": "model.py", "content": f"def build_model(params): return None\n# cost={4 if round_id == 1 else 6}\n"}],
                              summary=f"experiment {round_id}")
            return result()

        with tempfile.TemporaryDirectory() as tmp:
            run, backend, timeline, _ = self.execute(Path(tmp), action, fail_holdout=True)
            events = [json.loads(line) for line in (run/"events.jsonl").read_text(encoding="utf8").splitlines()]
            progress = [e for e in events if e["kind"] == "baseline_solve" and e["split"] == "train"]
            self.assertEqual([(e["step"], e["total"], e["stage"]) for e in progress],
                             [(1, 1, "start"), (1, 1, "finish")])
            self.assertEqual(progress[-1]["status"], "optimal")
            release, rounds = read_json(run / "release.json"), read_json(run / "rounds.json")
            self.assertEqual(rounds["rounds_completed"], 3)
            self.assertEqual(rounds["stop_reason"], "completed_rounds")
            self.assertEqual([row["champion_after"] for row in rounds["rounds"]], ["r1-formulation"] * 3)
            self.assertEqual([row["improved"] for row in rounds["rounds"]], [True, False, False])
            self.assertEqual(release["selection_before_holdout"], "r1-formulation")
            self.assertEqual(release["selected"], "baseline")
            self.assertFalse(release["improved"])
            self.assertIn("Rounds completed: 3/3", (run / "report.md").read_text())
        for role in ("diagnostic", "formulation"):
            calls = [(round_id, context) for actual, round_id, context in backend.calls if actual == role]
            self.assertEqual([round_id for round_id, _ in calls], [1, 2, 3])
            for round_id, context in calls[1:]:
                self.assertIn("# cost=4", context["sources"]["model.py"])
                self.assertEqual(context["measurements"][0]["wall_time"], 4)
                self.assertEqual([(r["instance_id"], r["wall_time"]) for r in context["reference_measurements"]],
                                 [("train", 10)])
                self.assertEqual(context["loop_state"]["round_id"], round_id)
                self.assertEqual(context["loop_state"]["champion"], "r1-formulation")
                self.assertTrue(any(row["name"] == "r1-formulation" and row["selected"] for row in context["history"]))
            self.assertTrue(any(row["name"] == "r2-formulation" and not row["selected"] for row in calls[-1][1]["history"]))
            rejected = next(h for h in calls[-1][1]["history"] if h["name"] == "r2-formulation")
            if role == "formulation":
                self.assertEqual([r["instance_id"] for r in rejected["training_observations"]], ["train"])
                self.assertGreater(rejected["training_observations"][0]["wall_time"],
                                   calls[-1][1]["measurements"][0]["wall_time"])
            else:
                self.assertNotIn("training_observations", rejected)
        first_test = next(index for index, row in enumerate(timeline) if row[0] == "solve" and row[2] == 3)
        self.assertTrue(all(row[0] != "agent" or row[1] == "reporter" for row in timeline[first_test:]))
        self.assertEqual(sum(row[0] == "solve" and row[2] == 3 for row in timeline), 2)
        for role, _, context in backend.calls:
            if role != "reporter":
                self.assertEqual([row["params"]["n"] for row in context["instances"]], [1])

    def test_approved_no_op_passes_exact_parent_and_metrics_to_dependent_tuner(self):
        for identical_file in (False, True):
            def action(role, round_id, context):
                if role == "formulation":
                    return result([{"path": "model.py", "content": context["sources"]["model.py"]}] if identical_file else [])
                if role == "tuning":
                    return result([{"path": "settings.json", "content": '{"presolving/maxrounds": 1}'}])
                return result()
            with self.subTest(identical_file=identical_file), tempfile.TemporaryDirectory() as tmp:
                run, backend, timeline, _ = self.execute(Path(tmp), action, rounds=1, inherit=True)
                history = read_json(run / "history.json")
                self.assertTrue(any(row["name"] == "r1-formulation" and row["status"] == "no_change" for row in history))
                self.assertEqual(read_json(run / "release.json")["selected"], "r1-tuning")
            context = next(context for role, _, context in backend.calls if role == "tuning")
            self.assertIn("# cost=10", context["sources"]["model.py"])
            self.assertEqual(context["measurements"][0]["wall_time"], 10)
            self.assertTrue(context["upstream"]["formulation"]["approve"])
            self.assertEqual(sum(role == "verifier" for role, _, _ in backend.calls), 1)
            self.assertFalse(any(row[0] == "solve" and row[1] == "r1-formulation" for row in timeline))

    def test_all_reference_timeouts_can_select_verified_proofs_without_claiming_a_ratio(self):
        def measured(candidate, reference, params, **kwargs):
            is_ref = Path(candidate) == Path(reference)
            return {"status": "timelimit" if is_ref else "optimal", "objective": 10,
                    "feasible": True, "objective_sense": "minimize", "verification_errors": [],
                    "gap": .1 if is_ref else 0, "solve_time": 10 if is_ref else 1,
                    "wall_time": 11 if is_ref else 2, "process_wall_time": 12 if is_ref else 3}
        def propose(role, round_id, context):
            return result([{"path":"model.py", "content":"def build_model(params): return None\n# candidate\n"}]
                          if role == "formulation" else [])
        with tempfile.TemporaryDirectory() as temp, patch("milp_lab.runner.run_instance", side_effect=measured), \
                patch("milp_lab.exporter.export_bundle"):
            root = Path(temp)
            run = optimize(self.project(root), {**DEFAULTS, "time_limit": 10, "seeds":[0], "rounds":1},
                           root/"runs", backend=Backend(propose, []), team=self.team())
            release = read_json(run/"release.json")
            self.assertEqual(release["selected"], "r1-formulation")
            self.assertIsNone(release["holdout"]["speedup"])
            self.assertIn("not measured", (run/"report.md").read_text())

    def test_explicit_rejection_blocks_dependencies_and_remains_in_next_round_history(self):
        def action(role, round_id, context):
            return result(approve=role != "formulation", summary="Do not inherit this unsupported proposal")
        with tempfile.TemporaryDirectory() as tmp:
            run, backend, _, _ = self.execute(Path(tmp), action, rounds=2, inherit=True)
            rounds = read_json(run / "rounds.json")
            self.assertEqual([(row["rejected"], row["skipped"]) for row in rounds["rounds"]], [(1, 1), (1, 1)])
        self.assertFalse(any(role == "tuning" for role, _, _ in backend.calls))
        context = next(context for role, round_id, context in backend.calls if role == "diagnostic" and round_id == 2)
        self.assertEqual({row["status"] for row in context["history"]}, {"proposal_rejected", "dependency_skipped"})

    def test_no_improvement_early_stop_is_explicit_and_default_disabled(self):
        for patience, expected, reason in ((0, 4, "completed_rounds"), (2, 2, "no_improvement")):
            with self.subTest(patience=patience), tempfile.TemporaryDirectory() as tmp:
                run, backend, _, _ = self.execute(Path(tmp), lambda *args: result(), rounds=4, patience=patience)
                progress = read_json(run / "rounds.json")
                self.assertEqual(progress["rounds_completed"], expected)
                self.assertEqual(progress["stop_reason"], reason)
                self.assertEqual(sum(role == "formulation" for role, _, _ in backend.calls), expected)
                self.assertEqual(progress["rounds"][-1]["no_improvement_rounds"], expected)

    def test_candidate_error_is_feedback_and_advisory_diagnostic_false_does_not_block(self):
        def action(role, round_id, context):
            if role == "formulation" and round_id == 1:
                raise RuntimeError("fixture candidate failure")
            return result(approve=role != "diagnostic")
        with tempfile.TemporaryDirectory() as tmp:
            run, backend, _, _ = self.execute(Path(tmp), action, rounds=2)
            self.assertEqual(read_json(run / "rounds.json")["rounds"][0]["failed"], 1)
        context = next(context for role, round_id, context in backend.calls if role == "formulation" and round_id == 2)
        self.assertTrue(any(row["status"] == "candidate_failed" and "fixture" in row["error"] for row in context["history"]))

    def test_diagnostic_failure_persists_round_summary_without_touching_holdout(self):
        def action(role, round_id, context):
            if role == "diagnostic" and round_id == 2:
                raise RuntimeError("fixture diagnostic failure")
            return result()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(RuntimeError, "diagnostic failure"):
                self.execute(root, action)
            run = next((root / "runs").iterdir())
            progress = read_json(run / "rounds.json")
            self.assertEqual(progress["rounds_completed"], 1)
            self.assertEqual(progress["stop_reason"], "diagnostic_failed")
            self.assertEqual(progress["rounds"][-1]["state"], "failed")
            self.assertEqual(progress["rounds"][-1]["failed"], 1)
            self.assertEqual(list((run / "measurements").glob("*-test.json")), [])

    def test_history_context_is_bounded_and_does_not_mutate_full_record(self):
        history = [{"name": f"r{i}", "status": "no_change", "proposal_summary": "x" * 10000} for i in range(100)]
        compact = feedback_history(history)
        self.assertLessEqual(len(compact), 60)
        self.assertLessEqual(len(json.dumps(compact, ensure_ascii=False).encode()), 60000)
        self.assertEqual(compact[-1]["name"], "r99")
        self.assertEqual(len(history[-1]["proposal_summary"]), 10000)

    def test_patience_config_validation_and_default(self):
        self.assertEqual(validate_config({})["no_improvement_patience"], 0)
        for value in (-1, 21, True, 1.5, "2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_config({"no_improvement_patience": value})


if __name__ == "__main__":
    unittest.main()
