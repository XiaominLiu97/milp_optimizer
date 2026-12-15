import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from milp_lab.mapping_repair import repair_index_split


BROKEN = """def map_solution(params, values):
    result = dict(values)
    for key in values:
        if key.startswith('total_demand_'):
            parts = key.split('_')
            if len(parts) == 5:
                try:
                    s, d, c, k = map(int, parts[1:])
                    if k == 1:
                        result['total_demand_%d_%d_%d_0' % (s,d,c)] = values[key]
                except ValueError:
                    continue
    return result
"""


def failed_row():
    return {"status": "error", "feasible": False, "wall_time": 0.1,
            "solution": {"total_demand_0_1_0_1": 1},
            "verification_errors": ["ValueError: Solution variable mismatch: missing=['total_demand_0_1_0_0'], extra=[]"]}


class MappingRepairTests(unittest.TestCase):
    def test_multitoken_prefix_split_recovers_indices_without_changing_values(self):
        row = failed_row()
        source, prefix = repair_index_split(BROKEN, [row])
        self.assertEqual(prefix, "total_demand_")
        self.assertEqual(source, BROKEN.replace("key.split('_')", "key.rsplit('_', 4)"))
        fixed = {}
        exec(source, fixed)
        self.assertEqual(fixed["map_solution"]({}, row["solution"]), {**row["solution"], "total_demand_0_1_0_0": 1})
        self.assertIsNone(repair_index_split(source, [row]))

    def test_unrelated_errors_ambiguous_source_and_missing_evidence_are_skipped(self):
        row = failed_row()
        for rows in ([], [{"verification_errors": []}], [{**row, "solution": {}}],
                     [{**row, "verification_errors": ["SCIP rejected original solution"]}],
                     [{**row, "verification_errors": [row["verification_errors"][0].replace("total_demand", "flow")]}]):
            self.assertIsNone(repair_index_split(BROKEN, rows))
        self.assertIsNone(repair_index_split(BROKEN + BROKEN, [row]))
        self.assertIsNone(repair_index_split(BROKEN.replace("== 5", "== 6"), [row]))

    def test_controller_keeps_original_and_revalidates_training_once(self):
        from milp_lab.orchestrator import DEFAULTS, optimize
        from milp_lab.storage import read_json, write_json

        for expect_success in (True, False):
            with self.subTest(expect_success=expect_success), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                project = root / "project"
                project.mkdir()
                (project / "model.py").write_text("def build_model(params): return None\n")
                write_json(project / "domain.json", {"type": "object"})
                write_json(project / "instances.json", {split: [{"id": split, "params": {"split": split}}]
                           for split in ("train", "validation", "test")})
                calls, solves = [], []

                class Backend:
                    def call(self, role, context, workdir):
                        calls.append((role, context))
                        files = [{"path": "mapping.py", "content": BROKEN}] if role == "formulation" else []
                        return {"files": files, "approve": True, "summary": role, "assumptions": [], "risks": []}

                def measured(candidate, reference, params, **kwargs):
                    name = Path(candidate).name
                    split = params["split"]
                    solves.append((name, split))
                    if name == "r1-formulation" or (not expect_success and name.endswith(".mapping-repair")):
                        return failed_row()
                    return {"status": "optimal", "feasible": True, "objective": 1, "objective_sense": "minimize",
                            "gap": 0, "verification_errors": [], "wall_time": 2 if name == "reference" else 1}

                with patch("milp_lab.runner.run_instance", side_effect=measured), patch("milp_lab.exporter.export_bundle"):
                    run = optimize(project, {**DEFAULTS, "rounds": 1, "seeds": [0]}, root/"runs", backend=Backend())
                hist = next(r for r in read_json(run/"history.json") if r["node_id"] == "formulation")
                self.assertEqual(hist["mapping_repair"]["passed_training_checks"], expect_success)
                self.assertTrue((run/"measurements/r1-formulation-train.json").is_file())
                self.assertEqual(solves.count(("r1-formulation.mapping-repair","train")), 1)
                self.assertEqual(sum(r=="formulation" for r,c in calls), 1)
                self.assertEqual(sum(r=="verifier" for r,c in calls), 1)
                self.assertEqual(hist["name"], "r1-formulation.mapping-repair" if expect_success else "r1-formulation")
                for role, ctx in calls:
                    if role != "reporter":
                        self.assertTrue(all(x["id"] == "train" for x in ctx.get("instances", [])))
                    if role == "verifier":
                        self.assertEqual(".rsplit" in ctx["candidate_sources"]["mapping.py"], expect_success)
                if not expect_success:
                    self.assertFalse(any(name.startswith("r1-formulation") and split!="train" for name,split in solves))
                else:
                    self.assertEqual(read_json(run/"release.json")["selected"], "r1-formulation.mapping-repair")
