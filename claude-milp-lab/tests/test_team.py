import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.team import (CONTRACT, FORMULATION_SKILL, NO_TOOL_ACCESS, default_team, prepare_context,
                           proposal_layers, validate_team, preview_node, effective_model)
from milp_lab.orchestrator import DEFAULTS, optimize
from milp_lab.storage import read_json, write_json
from milp_lab.formulation_reference import FORMULATION_REFERENCE


class TeamTests(unittest.TestCase):
    def test_native_skill_defaults_only_on_formulation(self):
        team = validate_team(default_team())
        for node in team["nodes"]:
            self.assertEqual(node["skills"], [FORMULATION_SKILL] if node["role"] == "formulation" else [])

    def test_legacy_missing_skills_preserves_custom_team_without_enabling_tools(self):
        team = default_team()
        for node in team["nodes"]:
            node.pop("skills")
        team["nodes"][1].update(prompt="My custom formulation prompt", reference="My custom method", context=["sources"])
        original = copy.deepcopy(team)
        normalized = validate_team(team)
        self.assertEqual(team, original)
        self.assertTrue(all(node["skills"] == [] for node in normalized["nodes"]))
        for before, after in zip(original["nodes"], normalized["nodes"]):
            self.assertEqual(after, {**before, "skills": []})

    def test_skill_selection_rejects_unknown_paths_duplicates_types_and_other_roles(self):
        for skills in (None, FORMULATION_SKILL, {}, [7], [[FORMULATION_SKILL]],
                       [FORMULATION_SKILL, FORMULATION_SKILL], ["other-skill"],
                       ["../llm4mip-formulation"], ["C:/skills/llm4mip-formulation"]):
            team = default_team()
            team["nodes"][1]["skills"] = skills
            with self.subTest(skills=skills), self.assertRaisesRegex(ValueError, "skills"):
                validate_team(team)
        for node_index in (0, 2, 3, 4, 5):
            team = default_team()
            team["nodes"][node_index]["skills"] = [FORMULATION_SKILL]
            with self.subTest(role=team["nodes"][node_index]["role"]), self.assertRaisesRegex(ValueError, "skills"):
                validate_team(team)

    def test_skill_context_audits_selection_without_broadening_source_visibility(self):
        node = default_team()["nodes"][1]
        node["context"] = ["sources"]
        node["source_files"] = ["model.py"]
        output = prepare_context(node, {"sources": {"model.py": "allowed", "solver.py": "hidden"}})
        self.assertEqual(output["agent"]["skills"], [FORMULATION_SKILL])
        self.assertNotIn(NO_TOOL_ACCESS, output["contract"])
        self.assertIn("Read on its installed skill resources", output["contract"])
        self.assertIn("Do not read project files, candidate files", output["contract"])
        self.assertEqual(output["sources"], {"model.py": "allowed"})
        self.assertNotIn("reference_material", output)
        output["agent"]["skills"].clear()
        self.assertEqual(node["skills"], [FORMULATION_SKILL])
        node["skills"] = []
        self.assertEqual(prepare_context(node, {})["contract"], CONTRACT)
        self.assertEqual(prepare_context(node, {})["agent"]["skills"], [])

    def test_skill_preview_separates_selection_from_loading_and_method_reference(self):
        project = Path(__file__).resolve().parents[1] / "examples" / "facility"
        team = default_team()
        node = team["nodes"][1]
        node["context"].remove("reference_material")
        preview = preview_node(team, "formulation", project)
        self.assertEqual(preview["context"]["agent"]["skills"], [FORMULATION_SKILL])
        self.assertNotIn("reference_material", preview["context"])
        self.assertIn("不代表已经加载", preview["summary"])
        self.assertIn("[Installed formulation skill]", preview["system_prompt"])
        node["skills"] = []
        node["context"].append("reference_material")
        preview = preview_node(team, "formulation", project)
        self.assertEqual(preview["context"]["agent"]["skills"], [])
        self.assertEqual(preview["context"]["reference_material"], node["reference"])
        self.assertNotIn("[Installed formulation skill]", preview["system_prompt"])

    def test_default_reference_is_editable_and_only_formulation_is_populated(self):
        team = default_team()
        formulation = next(n for n in team["nodes"] if n["role"] == "formulation")
        self.assertEqual(formulation["reference"], FORMULATION_REFERENCE)
        self.assertTrue(all(not n["reference"] for n in team["nodes"] if n["role"] != "formulation"))
        self.assertIn("reference_material", formulation["context"])
        self.assertIn("loop_state", formulation["context"])
        formulation["reference"] = "My reviewed family-specific method"
        self.assertEqual(validate_team(team)["nodes"][1]["reference"], formulation["reference"])

    def test_legacy_reference_migration_preserves_prompts_models_and_visibility(self):
        team = default_team()
        for node in team["nodes"]:
            node.pop("reference")
            node["prompt"] = "User's existing prompt"
            node["model"] = "custom-model"
            node["context"] = ["sources"]
        original = copy.deepcopy(team)
        normalized = validate_team(team)
        self.assertEqual(team, original)
        self.assertTrue(all(n["reference"] == "" for n in normalized["nodes"]))
        self.assertTrue(all(n["prompt"] == "User's existing prompt" and n["model"] == "custom-model"
                            and n["context"] == ["sources"] for n in normalized["nodes"]))

    def test_reference_size_and_type_are_validated(self):
        for reference in (None, 4, "x\x00y", "x" * 20001):
            team = default_team()
            team["nodes"][1]["reference"] = reference
            with self.subTest(reference_type=type(reference).__name__), self.assertRaisesRegex(ValueError, "reference"):
                validate_team(team)
        team["nodes"][1]["reference"] = "x" * 20000
        self.assertEqual(len(validate_team(team)["nodes"][1]["reference"]), 20000)

    def test_reference_and_loop_context_visibility_are_respected(self):
        node = default_team()["nodes"][1]
        node["reference"] = "Only this node's visible reference"
        loop = {"round_id": 2, "champion": "r1-formulation"}
        incoming = {"reference_material": "Should not replace node reference", "loop_state": loop}
        shown = prepare_context(node, incoming)
        self.assertEqual(shown["reference_material"], node["reference"])
        self.assertEqual(shown["loop_state"], loop)
        shown["loop_state"]["round_id"] = 99
        self.assertEqual(loop["round_id"], 2)
        node["context"] = ["sources"]
        hidden = prepare_context(node, incoming)
        self.assertNotIn("reference_material", hidden)
        self.assertNotIn("loop_state", hidden)
        node["context"] = ["reference_material"]
        node["reference"] = ""
        self.assertNotIn("reference_material", prepare_context(node, incoming))

    def test_preview_shows_selected_reference_and_marks_loop_state_as_placeholder(self):
        project = Path(__file__).resolve().parents[1] / "examples" / "facility"
        team = default_team()
        team["nodes"][1]["reference"] = "User-edited method with source citation"
        preview = preview_node(team, "formulation", project, config={**DEFAULTS, "rounds": 7})
        self.assertEqual(preview["context"]["reference_material"], team["nodes"][1]["reference"])
        self.assertEqual(preview["context"]["loop_state"]["max_rounds"], 7)
        self.assertIn("示例/占位", preview["summary"])
        self.assertIn("approve=true with files=[]", preview["context"]["contract"])
        team["nodes"][1]["context"].remove("reference_material")
        self.assertNotIn("reference_material", preview_node(team, "formulation", project)["context"])

    def test_model_override_and_legacy_team_migration(self):
        legacy = default_team()
        for node in legacy["nodes"]:
            node.pop("model")
        normalized = validate_team(legacy)
        self.assertTrue(all(n["model"] == "" for n in normalized["nodes"]))
        node = normalized["nodes"][0]
        self.assertEqual(effective_model(node, {"model": "global-model"}), "global-model")
        node["model"] = "provider/special-model"
        self.assertEqual(effective_model(node, {"model": "global-model"}), "provider/special-model")
        for invalid in ("--unsafe", "bad\nmodel", "https://evil?key=secret", 7):
            node["model"] = invalid
            with self.subTest(model=invalid), self.assertRaises(ValueError):
                validate_team(normalized)

    def test_actual_backend_receives_per_node_model_and_records_it(self):
        calls = []

        class FakeClaude:
            _system_prompt = staticmethod(lambda role, prompt, skills=None, tuning_mode="parameters": prompt)
            def __init__(self, config):
                self.config = config
            def call(self, role, context, workdir):
                calls.append((role, self.config["model"], context["agent"]["model"]))
                files = [{"path": "settings.json", "content": "{}"}] if role == "tuning" else []
                return dict(summary="fixture", files=files, assumptions=[], risks=[], approve=True)

        def measured(candidate, reference, params, **kwargs):
            return dict(status="optimal", objective=10, objective_sense="minimize", feasible=True,
                        verification_errors=[], gap=0, wall_time=4 if candidate == reference else 1)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            (project / "model.py").write_text("def build_model(params): return None\n")
            write_json(project / "domain.json", {"type": "object"})
            write_json(project / "instances.json", {split: [{"id": split, "params": {"n": index}}]
                       for index, split in enumerate(("train", "validation", "test"))})
            team = default_team()
            team["nodes"][2]["tuning_mode"] = "parameters"
            team["nodes"] = [n for n in team["nodes"] if n["id"] in {"diagnostic", "tuning", "verifier"}]
            team["nodes"][0]["model"] = "diagnostic-model"
            team["nodes"][1]["model"] = "provider/tuning-model"
            team["nodes"][2]["depends_on"] = ["tuning"]
            with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "local-test-only"}), \
                 patch("milp_lab.agents.ClaudeBackend", FakeClaude), \
                 patch("milp_lab.agents.find_claude", return_value="fixture"), \
                 patch("milp_lab.runner.run_instance", side_effect=measured), \
                 patch("milp_lab.exporter.export_bundle"):
                run = optimize(project, {**DEFAULTS, "rounds": 1, "seeds": [0],
                               "claude": {"model": "review-default"}}, root / "runs", team=team)
            self.assertEqual(calls, [("diagnostic", "diagnostic-model", "diagnostic-model"),
                                    ("tuning", "provider/tuning-model", "provider/tuning-model"),
                                    ("verifier", "review-default", "review-default")])
            invocation = read_json(run / "workspaces/tuning/r1-tuning/invocation.json")
            self.assertEqual(invocation["model"], "provider/tuning-model")
            self.assertEqual(invocation["backend"], "claude_code")

    def test_default_and_candidate_dependency_schedule(self):
        team = validate_team(default_team())
        self.assertEqual(len(proposal_layers(team)[0]), 3)
        tuning = next(n for n in team["nodes"] if n["id"] == "tuning")
        tuning["depends_on"].append("formulation")
        tuning["base_from"] = "formulation"
        layers = proposal_layers(validate_team(team))
        self.assertEqual([n["id"] for n in layers[1]], ["tuning"])

    def test_cycles_and_workspace_escape_rejected(self):
        team = default_team()
        team["nodes"][1]["depends_on"].append("tuning")
        team["nodes"][2]["depends_on"].append("formulation")
        with self.assertRaises(ValueError):
            validate_team(team)
        for workspace in ("../outside", "/tmp", "D:/outside", "x\x00z", "a//b"):
            team = default_team()
            team["nodes"][1]["workspace"] = workspace
            with self.subTest(workspace=workspace), self.assertRaises(ValueError):
                validate_team(team)

    def test_fixed_stage_reachability_is_required(self):
        team = default_team()
        team["nodes"][1]["depends_on"] = []
        with self.assertRaises(ValueError):
            validate_team(team)
        team = default_team()
        team["nodes"][4]["depends_on"] = ["tuning"]
        with self.assertRaises(ValueError):
            validate_team(team)

    def test_visibility_filters_sources_but_does_not_mutate_inputs(self):
        node = default_team()["nodes"][1]
        node["context"] = ["sources", "measurements"]
        node["source_files"] = ["model.py"]
        context = {"sources": {"model.py": "code", "settings.json": "private"},
                   "instances": [{"secret": 1}], "measurements": []}
        output = prepare_context(node, context, {"diagnostic": {"summary": "hidden"}})
        self.assertEqual(output["sources"], {"model.py": "code"})
        self.assertNotIn("instances", output)
        self.assertNotIn("upstream", output)
        self.assertIn("contract", output)
        self.assertIn("settings.json", context["sources"])

    def test_preview_never_includes_test_inputs_or_nonexistent_role_sources(self):
        project = Path(__file__).resolve().parents[1] / "examples" / "facility"
        view = preview_node(default_team(), "reporter", project)
        self.assertNotIn("sources", view["context"])
        self.assertNotIn("instances", view["context"])
        view = preview_node(default_team(), "formulation", project)
        self.assertEqual(view["context"]["instances"], read_json(project / "instances.json")["train"])
        view = preview_node(default_team(), "diagnostic", project)
        self.assertIn("model.py", view["context"]["original_sources"])
        self.assertEqual(view["context"]["reference_measurements"], [])
        self.assertEqual(view["context"]["diagnostic"], {})
        self.assertEqual(view["context"]["instances"], read_json(project / "instances.json")["train"])

    def test_inherited_candidate_and_metrics_reach_downstream_and_snapshot_prompt(self):
        class Backend:
            calls = []
            def call(self, role, context, workdir):
                self.calls.append((role, copy.deepcopy(context)))
                files = []
                if role == "formulation":
                    files = [{"path": "model.py", "content": "def build_model(params): return None\n# improved"}]
                elif role == "tuning":
                    files = [{"path": "settings.json", "content": "{}"}]
                return dict(summary="fixture", files=files, assumptions=[], risks=[], approve=True)

        def measured(candidate, reference, params, **kwargs):
            return dict(status="optimal", objective=10, objective_sense="minimize", feasible=True,
                        verification_errors=[], gap=0, wall_time=4 if candidate == reference else 1)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            (project / "model.py").write_text("def build_model(params): return None\n")
            write_json(project / "domain.json", {"type": "object"})
            write_json(project / "instances.json", {split: [{"id": split, "params": {"n": index}}]
                       for index, split in enumerate(("train", "validation", "test"))})
            team = default_team()
            tuning = team["nodes"][2]
            tuning["tuning_mode"] = "parameters"
            tuning.update(base_from="formulation", depends_on=["formulation"], workspace="custom/tuner", prompt="Only tune the inherited model")
            team["nodes"][1]["reference"] = "Verified exact projection with full solution lift"
            backend = Backend()
            with patch("milp_lab.runner.run_instance", side_effect=measured), patch("milp_lab.exporter.export_bundle"):
                run = optimize(project, {**DEFAULTS, "rounds": 1, "seeds": [0]}, root / "runs", backend=backend, team=team)
            tuning_context = next(c for role, c in backend.calls if role == "tuning")
            formulation_context = next(c for role, c in backend.calls if role == "formulation")
            self.assertEqual(formulation_context["reference_material"], team["nodes"][1]["reference"])
            saved_context = read_json(run / "workspaces/formulation/r1-formulation/context.json")
            self.assertEqual(saved_context["reference_material"], team["nodes"][1]["reference"])
            self.assertNotIn("reference_material", tuning_context)
            self.assertIn("# improved", tuning_context["sources"]["model.py"])
            self.assertEqual(tuning_context["measurements"][0]["wall_time"], 1)
            self.assertIn("formulation", tuning_context["upstream"])
            prompt = (run / "workspaces/custom/tuner/r1-tuning/system_prompt.txt").read_text()
            self.assertIn("Only tune the inherited model", prompt)
            self.assertEqual(read_json(run / "team.json"), team)
            reporter_context = next(c for role, c in backend.calls if role == "reporter")
            self.assertIn("reviews", reporter_context["upstream"]["verifier"])
