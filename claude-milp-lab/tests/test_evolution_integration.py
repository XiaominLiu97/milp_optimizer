import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.agents import ClaudeBackend
from milp_lab.evaluation import compare
from milp_lab.orchestrator import DEFAULTS, optimize
from milp_lab.storage import apply_proposal, read_json, write_json
from milp_lab.team import default_team, validate_team, prepare_context


def proposal(files=None):
    return {"summary": "integration fixture", "files": files or [], "assumptions": [], "risks": [], "approve": True}


class EvolutionIntegrationTests(unittest.TestCase):
    def test_score_failures_block_validation_and_holdout_promotion(self):
        row = {"instance_id": "heldout", "seed": 0, "status": "optimal", "feasible": True,
               "objective": 1.0, "objective_sense": "minimize", "wall_time": 1.0, "gap": 0}
        candidate = {**row, "wall_time": 0.1, "policy_stats": {"score_failures": 1}}
        self.assertFalse(compare([row], [candidate], DEFAULTS)["eligible"])
        candidate["policy_stats"] = {"score_failures": 0, "branch_calls": 0, "branch_fallback": 1}
        self.assertTrue(compare([row], [candidate], DEFAULTS)["eligible"])

    def test_mode_and_budgets_cannot_escape_role_or_bounds(self):
        for updates in ({"tuning_mode": "unknown"}, {"tuning_mode": []},
                        {"evolution": {"generations": 100}},
                        {"evolution": {"generations": 2, "population_size": 2, "islands": 3, "repair_attempts": 1}}):
            team = default_team()
            team["nodes"][2].update(updates)
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                validate_team(team)
        team = default_team()
        team["nodes"][1]["tuning_mode"] = "milp_evo"
        with self.assertRaises(ValueError):
            validate_team(team)
        for node in team["nodes"]:
            node.pop("tuning_mode", None)
            node.pop("evolution", None)
        self.assertTrue(all(node["tuning_mode"] == "parameters" for node in validate_team(team)["nodes"]))

    def test_evolution_contract_and_visibility_are_mode_scoped(self):
        node = default_team()["nodes"][2]
        node["context"] = []
        context = {"sources": {"model.py": "not selected"}, "history": ["not selected"],
                   "evolution": {"phase": "mutation", "parents": []}}
        self.assertNotIn("evolution", prepare_context(node, context))
        node["tuning_mode"] = "milp_evo"
        prepared = prepare_context(node, context)
        self.assertEqual(prepared["evolution"]["phase"], "mutation")
        self.assertNotIn("sources", prepared)
        self.assertNotIn("history", prepared)
        prompt = ClaudeBackend.system_prompt("tuning", skills=[], tuning_mode="milp_evo")
        self.assertIn("cut_score(features)", prompt)
        self.assertNotIn("Only settings.json may appear", prompt)
        self.assertIn("Only settings.json may appear", ClaudeBackend.system_prompt("tuning"))

    def test_solver_file_permission_requires_selected_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = root / "parent"
            parent.mkdir()
            (parent / "model.py").write_text("def build_model(p): return None")
            (parent / "domain.json").write_text('{}')
            value = proposal([{"path": "solver.py", "content": "def configure(model,params): pass"}])
            with self.assertRaises(ValueError):
                apply_proposal(parent, root / "blocked", "tuning", value)
            dest = apply_proposal(parent, root / "allowed", "tuning", value, tuning_mode="milp_evo")
            self.assertTrue((dest / "solver.py").is_file())
            with self.assertRaises(ValueError):
                apply_proposal(parent, root / "bad", "tuning", proposal([
                    {"path": "settings.json", "content": '{}'}]), tuning_mode="milp_evo")

    def test_inner_evolution_is_training_only_then_outer_review_validation_and_single_holdout(self):
        calls, measured = [], []

        class Backend:
            def call(self, role, context, workdir):
                calls.append((role, copy.deepcopy(context)))
                if role == "tuning" and context.get("evolution", {}).get("phase") != "reflection":
                    number = len(calls)
                    return proposal([{"path": "solver.py", "content":
                        f'def cut_score(features):\n    return features["efficacy"] * {number}\n\n'
                        'def branch_score(features):\n    return features["fractionality"]\n'}])
                return proposal()

        def benchmark(candidate, reference, params, **kwargs):
            measured.append((str(candidate), params["split"]))
            cost = 0.2 if (Path(candidate) / "solver.py").is_file() else 1.0
            return {"status": "optimal", "objective": 1.0, "objective_sense": "minimize", "gap": 0,
                    "feasible": True, "verification_errors": [], "wall_time": cost, "process_wall_time": cost}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "input"
            project.mkdir()
            (project / "model.py").write_text("def build_model(params): return None")
            write_json(project / "domain.json", {"type": "object"})
            write_json(project / "instances.json", {split: [{"id": split, "params": {"split": split}}]
                       for split in ("train", "validation", "test")})
            team = default_team()
            for node in team["nodes"]:
                if node["role"] in {"formulation", "heuristic"}:
                    node["enabled"] = False
                if node["role"] == "tuning":
                    node["tuning_mode"] = "milp_evo"
                    node["evolution"] = {"generations": 2, "population_size": 2, "islands": 2, "repair_attempts": 0}
            with patch("milp_lab.runner.run_instance", side_effect=benchmark), \
                    patch("milp_lab.exporter.export_bundle"):
                run = optimize(project, {**DEFAULTS, "rounds": 1, "seeds": [0]}, root / "runs", backend=Backend(), team=team)
            self.assertTrue((run / "evolution" / "r1-tuning" / "evolution.json").is_file())
            release = read_json(run / "release.json")
            self.assertEqual(release["selected"], "r1-tuning")
            self.assertTrue((run / "candidates" / "r1-tuning" / "solver.py").is_file())
        self.assertEqual(sum(split == "test" for _, split in measured), 2)  # Paired baseline/candidate final holdout.
        inner = [(path, split) for path, split in measured if "/evolution/" in path.replace("\\", "/")]
        self.assertTrue(inner)
        self.assertTrue(all(split == "train" for _, split in inner))
        evolution_calls = [context for role, context in calls if role == "tuning"]
        self.assertTrue(any(c["evolution"]["phase"] == "reflection" for c in evolution_calls))
        self.assertTrue(all([instance["id"] for instance in c.get("instances", [])] == ["train"]
                            for c in evolution_calls))
