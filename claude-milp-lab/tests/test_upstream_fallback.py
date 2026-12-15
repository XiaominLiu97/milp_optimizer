"""Execute the real evolution loop with deterministic model/solver fixtures."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.orchestrator import DEFAULTS, optimize, resolve_candidate_parent
from milp_lab.storage import read_json, write_json
from milp_lab.team import default_team, prepare_context, validate_team


def proposal(files=None, approve=True):
    return {"summary": "fixture", "files": files or [], "approve": approve, "assumptions": [], "risks": []}


class UpstreamFallbackTests(unittest.TestCase):
    def team(self, policy="champion", mode="milp_evo"):
        team = default_team()
        for node in team["nodes"]:
            if node["role"] == "heuristic":
                node["enabled"] = False
            if node["role"] == "tuning":
                node.update(tuning_mode=mode, upstream_failure_policy=policy,
                            depends_on=["diagnostic", "formulation"], base_from="formulation",
                            evolution={"generations": 1, "population_size": 2, "islands": 2, "repair_attempts": 0})
        return team

    def execute(self, root, outcome="error", policy="champion", mode="milp_evo", rounds=1, reject_review=False, bad_holdout=False):
        calls, measured = [], []
        project = root / "input"
        project.mkdir()
        (project / "model.py").write_text("def build_model(params): return None\n# ORIGINAL\n")
        write_json(project / "domain.json", {"type": "object"})
        write_json(project / "instances.json", {split: [{"id": split, "params": {"split": split}}]
                   for split in ("train", "validation", "test")})

        class Backend:
            def call(self, role, context, workdir):
                calls.append((role, copy.deepcopy(context)))
                if role == "formulation":
                    if outcome == "error":
                        raise RuntimeError("API Error: 504 fixture upstream timeout")
                    if outcome == "reject":
                        return proposal([{"path": "model.py", "content": "# REJECTED"}], approve=False)
                    if outcome in {"invalid", "valid"}:
                        return proposal([{"path": "model.py", "content": "def build_model(params): return None\n# " + outcome.upper()}])
                    return proposal()
                if role == "tuning":
                    return proposal([{"path": "solver.py", "content":
                        f'def cut_score(features):\n    return features["efficacy"] * {len(calls)}\n\n'
                        'def branch_score(features):\n    return features["fractionality"]\n'}])
                return proposal(approve=not (reject_review and role == "verifier"))

        def benchmark(candidate, reference, params, **kwargs):
            candidate = Path(candidate)
            model = (candidate / "model.py").read_text()
            evolved = (candidate / "solver.py").is_file()
            measured.append((str(candidate), params["split"], model))
            cost = 0.2 if evolved else 0.8 if "# VALID" in model else 1.0
            invalid = "# INVALID" in model
            holdout_mismatch = bad_holdout and params["split"] == "test" and evolved
            return {"status": "optimal", "objective": 2.0 if holdout_mismatch else 1.0,
                    "objective_sense": "minimize", "gap": 0, "feasible": not invalid,
                    "verification_errors": ["invalid mapping"] if invalid else [],
                    "wall_time": cost, "process_wall_time": cost}

        with patch("milp_lab.runner.run_instance", side_effect=benchmark), patch("milp_lab.exporter.export_bundle"):
            run = optimize(project, {**DEFAULTS, "rounds": rounds, "seeds": [0]}, root / "runs",
                           backend=Backend(), team=self.team(policy, mode))
        return run, calls, measured

    def test_failed_rejected_and_invalid_upstream_reach_real_evolution_and_outer_gates(self):
        for outcome in ("error", "reject", "invalid"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as temp:
                run, calls, measured = self.execute(Path(temp), outcome)
                trace = read_json(run / "evolution" / "r1-tuning" / "evolution.json")
                self.assertEqual(trace["counts"]["benchmarks"], 2)
                self.assertEqual(trace["counts"]["agent_calls"], 2)
                history = read_json(run / "history.json")
                tuning = next(row for row in history if row["node_id"] == "tuning")
                self.assertEqual(tuning["status"], "evaluated")
                self.assertTrue(tuning["train"]["eligible"])
                self.assertTrue(tuning["validation"]["eligible"])
                self.assertEqual(tuning["upstream_fallback"]["selected_base"], "baseline")
                self.assertEqual(read_json(run / "rounds.json")["rounds"][0]["fallbacks"], 1)
                self.assertEqual(read_json(run / "release.json")["selected"], "r1-tuning")
                selection = read_json(run / "evolution" / "r1-tuning" / "parent_selection.json")
                self.assertEqual(selection["upstream_fallback"], tuning["upstream_fallback"])
                events = [json.loads(line) for line in (run / "events.jsonl").read_text().splitlines()]
                self.assertEqual(sum(row["kind"] == "upstream_fallback" for row in events), 1)
                for role, context in calls:
                    if role == "tuning":
                        self.assertIn("# ORIGINAL", context["sources"]["model.py"])
                        self.assertEqual(context["measurements"][0]["process_wall_time"], 1.0)
                        self.assertEqual(context["upstream_fallback"]["selected_base"], "baseline")
                        self.assertNotIn("formulation", context.get("upstream", {}))
                        self.assertEqual([row["id"] for row in context["instances"]], ["train"])
                self.assertTrue(any(role == "verifier" for role, _ in calls))
                self.assertEqual(sum(split == "test" for _, split, _ in measured), 2)
                self.assertTrue(all(split == "train" for name, split, _ in measured
                                    if "/evolution/" in name.replace("\\", "/")))

    def test_default_skip_and_ordinary_tuning_remain_strict(self):
        for mode in ("parameters", "milp_evo"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                run, calls, _ = self.execute(Path(temp), policy="skip", mode=mode)
                self.assertFalse(any(role == "tuning" for role, _ in calls))
                self.assertFalse((run / "evolution").exists())
                row = next(row for row in read_json(run / "history.json") if row["node_id"] == "tuning")
                self.assertEqual(row["status"], "dependency_skipped")

    def test_valid_upstream_is_inherited_without_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            run, calls, _ = self.execute(Path(temp), outcome="valid")
            row = next(row for row in read_json(run / "history.json") if row["node_id"] == "tuning")
            self.assertNotIn("upstream_fallback", row)
            self.assertTrue(row["parent"].endswith("r1-formulation"))
            for role, context in calls:
                if role == "tuning":
                    self.assertIn("# VALID", context["sources"]["model.py"])
                    self.assertEqual(context["measurements"][0]["process_wall_time"], 0.8)

    def test_second_round_falls_back_to_actual_champion_not_original_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            run, _, _ = self.execute(Path(temp), rounds=2)
            selection = read_json(run / "evolution" / "r2-tuning" / "parent_selection.json")
            self.assertEqual(selection["upstream_fallback"]["selected_base"], "r1-tuning")
            self.assertTrue(selection["parent"].endswith("r1-tuning"))

    def test_fallback_does_not_bypass_review_or_holdout(self):
        for bad_review, bad_holdout in ((True, False), (False, True)):
            with self.subTest(bad_review=bad_review), tempfile.TemporaryDirectory() as temp:
                run, _, _ = self.execute(Path(temp), reject_review=bad_review, bad_holdout=bad_holdout)
                release = read_json(run / "release.json")
                self.assertEqual(release["selected"], "baseline")
                self.assertFalse(release["improved"])
                self.assertTrue((run / "evolution" / "r1-tuning" / "evolution.json").is_file())

    def test_missing_parent_and_invalid_parent_are_resolved_without_inheriting_bad_code(self):
        node = self.team()["nodes"][2]
        for prepared in ({}, {"formulation": {"candidate": Path("BAD"), "train_rows": [{"verification_errors": ["bad"]}]}}):
            selection = resolve_candidate_parent(node, Path("GOOD"), "known-good", ["good metrics"], prepared, set())
            self.assertEqual(selection["parent"], Path("GOOD"))
            self.assertEqual(selection["measurements"], ["good metrics"])
            self.assertEqual(selection["upstream_fallback"]["selected_base"], "known-good")

    def test_policy_schema_legacy_default_and_mandatory_provenance(self):
        legacy = default_team()
        for node in legacy["nodes"]:
            node.pop("upstream_failure_policy")
        self.assertTrue(all(node["upstream_failure_policy"] == "skip" for node in validate_team(legacy)["nodes"]))
        validate_team(self.team(mode='parameters',policy='champion'))
        for mode, policy in (("milp_evo", "unknown"), ("milp_evo", True)):
            with self.subTest(mode=mode, policy=policy), self.assertRaises(ValueError):
                validate_team(self.team(mode=mode, policy=policy))
        team = self.team()
        team["nodes"][1]["upstream_failure_policy"] = "champion"
        with self.assertRaises(ValueError):
            validate_team(team)
        node = self.team()["nodes"][2]
        node["context"] = []
        metadata = {"selected_base": "baseline", "reason": "fixture"}
        context = prepare_context(node, {"upstream_fallback": metadata, "sources": {"model.py": "hidden"}})
        self.assertEqual(context["upstream_fallback"], metadata)
        self.assertNotIn("sources", context)

    def test_fallback_policy_requires_paired_verified_feasible_parent_measurements(self):
        node = self.team()["nodes"][2]
        good = {"instance_id": "train", "seed": 0, "status": "optimal", "feasible": True,
                "objective": 1.0, "verification_errors": []}
        bad_rows = [[], None, [{}], [good, good],
                    [{**good, "seed": 1}], [{**good, "instance_id": "validation"}],
                    [{key: value for key, value in good.items() if key != "seed"}],
                    [{**good, "feasible": False}], [{**good, "status": "infeasible"}],
                    [{**good, "policy_stats": {"score_failures": 1}}]]
        bad_rows.extend([{**good, "status": status}]
                        for status in ("unknown", "timeout", "unbounded", "inforunbd", "error", None, "unexpected"))
        for rows in bad_rows:
            with self.subTest(rows=rows):
                selection = resolve_candidate_parent(node, Path("GOOD"), "known-good", [good],
                    {"formulation": {"candidate": Path("BAD"), "train_rows": rows}}, set())
                self.assertEqual(selection["parent"], Path("GOOD"))
                self.assertEqual(selection["upstream_fallback"]["selected_base"], "known-good")
        # Parent objective equality is deliberately left to the outer correctness
        # and release gates; a valid feasible parent can still be inherited.
        valid = {**good, "objective": 2.0, "status": "timelimit"}
        inherited = resolve_candidate_parent(node, Path("GOOD"), "known-good", [good],
            {"formulation": {"candidate": Path("VALID"), "train_rows": [valid]}}, set())
        self.assertEqual(inherited["parent"], Path("VALID"))
        self.assertNotIn("upstream_fallback", inherited)

    def test_paired_infeasible_baseline_semantics_and_legacy_skip_behavior_are_preserved(self):
        node = self.team()["nodes"][2]
        infeasible = {"instance_id": "train", "seed": 0, "status": "infeasible", "feasible": False}
        prepared = {"formulation": {"candidate": Path("PARENT"), "train_rows": [infeasible]}}
        inherited = resolve_candidate_parent(node, Path("BASE"), "baseline", [infeasible], prepared, set())
        self.assertEqual(inherited["parent"], Path("PARENT"))
        self.assertNotIn("upstream_fallback", inherited)
        node["upstream_failure_policy"] = "skip"
        prepared["formulation"]["train_rows"] = []
        inherited = resolve_candidate_parent(node, Path("BASE"), "baseline", [infeasible], prepared, set())
        self.assertEqual(inherited["parent"], Path("PARENT"))


if __name__ == "__main__":
    unittest.main()
