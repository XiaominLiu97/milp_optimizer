import ast
import json
import math
from pathlib import Path
import random
import tempfile
from types import SimpleNamespace
import unittest

from milp_lab.solver_policy import DEFAULT_POLICY, POLICY_CONTRACT, compile_policy, validate_policy

try:
    from pyscipopt import Model, SCIP_PARAMSETTING, SCIP_RESULT, quicksum
    SCIP_AVAILABLE = True
except ImportError:
    SCIP_AVAILABLE = False


BAD_SCORE = "(1e100 * 1e100 * 1e100 * 1e100) - (1e100 * 1e100 * 1e100 * 1e100)"


def module_for(source=DEFAULT_POLICY):
    namespace = {}
    exec(compile_policy(source), namespace)
    return SimpleNamespace(**namespace), namespace


def model_fixture():
    rng = random.Random(13)
    model = Model("joint_policy_test")
    model.hideOutput()
    model.setPresolve(SCIP_PARAMSETTING.OFF)
    model.setHeuristics(SCIP_PARAMSETTING.OFF)
    model.setIntParam("separating/maxroundsroot", 1)
    model.setIntParam("separating/maxrounds", 0)
    model.setIntParam("propagating/maxroundsroot", 0)
    model.setIntParam("propagating/maxrounds", 0)
    model.setRealParam("limits/time", 10.0)
    variables = [model.addVar(name=f"x_{i}", vtype="B") for i in range(28)]
    profits = [rng.randrange(10, 60) for _ in variables]
    for row in range(4):
        weights = [rng.randrange(1, 50) for _ in variables]
        model.addCons(quicksum(w * x for w, x in zip(weights, variables)) <= int(sum(weights) * .37), name=f"capacity_{row}")
    model.setObjective(quicksum(p * x for p, x in zip(profits, variables)), "maximize")
    return model


class PolicyValidationTests(unittest.TestCase):
    def test_contract_and_descriptor_are_json_serializable(self):
        descriptor = validate_policy(DEFAULT_POLICY)
        self.assertIn("efficacy", descriptor["features"]["cut_score"])
        self.assertTrue(descriptor["replaces_solver_hook"])
        json.dumps({"contract": POLICY_CONTRACT, "policy": descriptor}, allow_nan=False)
        compile(compile_policy(DEFAULT_POLICY), "solver.py", "exec")

    def test_rejects_executable_or_unbounded_python_and_unknown_features(self):
        bodies = ["import os\n    return 0", "return __import__('os').getcwd()", "return features.__class__",
                  "features['efficacy'] = 0\n    return 0", "return open('file')", "return cut_score(features)",
                  "while True:\n        pass\n    return 0", "return sum(x for x in features)",
                  "return [1] * 10000", "return 2 ** 100000000", "return features['unknown']",
                  "return math.factorial(100000)", "return features.get('__class__')", "return 1e999",
                  "global secret\n    return 0", "features = 1\n    return 0", "return {'x': 1}",
                  "return float('nan')", "return lambda: 0"]
        for body in bodies:
            source = "def cut_score(features):\n    " + body + "\n\ndef branch_score(features):\n    return 0\n"
            with self.subTest(body=body), self.assertRaises(ValueError):
                compile_policy(source)
        for source in (DEFAULT_POLICY + "\nprint('unsafe')", DEFAULT_POLICY.replace("cut_score(features)", "cut_score(features=1)"),
                       DEFAULT_POLICY.replace("def cut_score", "@float\ndef cut_score"), "x" * 50001):
            with self.assertRaises(ValueError):
                compile_policy(source)

    def test_pure_numeric_locals_and_branching_work_and_avoid_big_integer_growth(self):
        source = '''def cut_score(features):
    score = (features["efficacy"] > 0) + (features["nnz"] > 0)
    if features["root"]:
        score = score * score
    else:
        score = math.log1p(abs(score))
    return score / max(1, features.get("nnz", 0))

def branch_score(features):
    return min(1, features["pseudocost"]) if features["is_binary"] else 0
'''
        generated = compile_policy(source)
        self.assertIn("score = float(", generated)
        tree = ast.parse(generated)
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in {"cut_score", "branch_score"}]
        scope = {"math": math}
        exec(compile(ast.Module(body=functions, type_ignores=[]), "policy", "exec"), scope)
        self.assertEqual(scope["cut_score"]({"efficacy": 1., "nnz": 4., "root": 1.}), 1.)
        self.assertEqual(scope["branch_score"]({"pseudocost": 2., "is_binary": 1.}), 1.)


@unittest.skipUnless(SCIP_AVAILABLE, "PySCIPOpt is required for native callback tests")
class NativePolicyTests(unittest.TestCase):
    def test_cut_ranking_preserves_all_optional_and_forced_rows_and_limit(self):
        policy, _ = module_for()
        cuts = [SimpleNamespace(score=score, getNNonz=lambda: 4) for score in (1, 3, 2)]
        forced = [object(), object()]
        original_forced = list(forced)
        fake = SimpleNamespace(model=SimpleNamespace(getDepth=lambda: 0, getCutEfficacy=lambda row: row.score,
             getRowObjParallelism=lambda row: 0., getRowNumIntCols=lambda row: 2))
        result = policy._PolicyCutsel.cutselselect(fake, cuts, forced, True, 2)
        self.assertEqual(result["nselectedcuts"], 2)  # Forced rows are already excluded from this budget by SCIP.
        self.assertEqual([row.score for row in result["cuts"]], [3, 2, 1])
        self.assertEqual({id(row) for row in result["cuts"]}, {id(row) for row in cuts})
        self.assertEqual(forced, original_forced)
        self.assertEqual(result["result"], SCIP_RESULT.SUCCESS)

    def test_branch_choice_obeys_priority_and_excludes_implicit_candidates(self):
        policy, _ = module_for()
        variables = [SimpleNamespace(getNLocksUp=lambda: 1, getNLocksDown=lambda: 1,
                     getObj=lambda: 1, vtype=lambda: "BINARY") for _ in range(3)]
        chosen = []
        fake = SimpleNamespace(model=SimpleNamespace(getLPBranchCands=lambda: (variables, [.2, .5, .5], [.2, .5, .5], 2, 1, 1),
                  getDepth=lambda: 1, getVarPseudocostScore=lambda var, val: val * 10, branchVar=chosen.append))
        result = policy._PolicyBranchrule.branchexeclp(fake, True)
        self.assertEqual(result["result"], SCIP_RESULT.BRANCHED)
        self.assertEqual(len(chosen), 1)
        self.assertIs(chosen[0], variables[0])

    def test_nonfinite_and_exception_scores_return_legal_fallback_without_actions(self):
        for expression in (BAD_SCORE, "1 / 0", "math.sqrt(-1)"):
            source = f"def cut_score(features):\n    return {expression}\n\ndef branch_score(features):\n    return {expression}\n"
            policy, _ = module_for(source)
            cut = SimpleNamespace(getNNonz=lambda: 1)
            variable = SimpleNamespace(getNLocksUp=lambda: 1, getNLocksDown=lambda: 1, getObj=lambda: 1, vtype=lambda: "BINARY")
            actions = []
            model = SimpleNamespace(getDepth=lambda: 0, getCutEfficacy=lambda row: 1., getRowObjParallelism=lambda row: 0.,
                 getRowNumIntCols=lambda row: 1, getLPBranchCands=lambda: ([variable], [.5], [.5], 1, 1, 0),
                 getVarPseudocostScore=lambda var, val: 1., branchVar=actions.append)
            fake = SimpleNamespace(model=model)
            with self.subTest(expression=expression):
                result = policy._PolicyCutsel.cutselselect(fake, [cut], [], True, 1)
                self.assertEqual(result["result"], SCIP_RESULT.DIDNOTFIND)
                self.assertEqual(result["nselectedcuts"], 0)
                self.assertEqual(policy._PolicyBranchrule.branchexeclp(fake, True)["result"], SCIP_RESULT.DIDNOTRUN)
                self.assertEqual(actions, [])
                self.assertEqual(policy.MILP_EVO_STATS["score_failures"], 2)

    def test_empty_lp_candidates_are_normal_fallback_not_score_failure(self):
        policy, _ = module_for()
        fake = SimpleNamespace(model=SimpleNamespace(getLPBranchCands=lambda: ([], [], [], 0, 0, 0)))
        self.assertEqual(policy._PolicyBranchrule.branchexeclp(fake, False)["result"], SCIP_RESULT.DIDNOTRUN)
        self.assertEqual(policy.MILP_EVO_STATS["branch_fallback"], 1)
        self.assertEqual(policy.MILP_EVO_STATS["score_failures"], 0)

    def test_real_scip_calls_both_plugins_and_preserves_optimum(self):
        baseline = model_fixture()
        baseline.optimize()
        self.assertEqual(str(baseline.getStatus()), "optimal")
        optimum = baseline.getObjVal()
        baseline.freeProb()
        for source, fallback in ((DEFAULT_POLICY, False),
                 (f"def cut_score(features):\n    return {BAD_SCORE}\n\ndef branch_score(features):\n    return {BAD_SCORE}\n", True)):
            with self.subTest(fallback=fallback):
                policy, namespace = module_for(source)
                candidate = model_fixture()
                try:
                    policy.configure(candidate, {})
                    candidate.optimize()
                    self.assertEqual(str(candidate.getStatus()), "optimal")
                    self.assertAlmostEqual(candidate.getObjVal(), optimum)
                    stats = namespace["_POLICY_STATS"]
                    self.assertGreater(stats["cut_calls"], 0, stats)
                    self.assertGreater(stats["branch_calls"], 0, stats)
                    self.assertGreater(stats["cut_fallback" if fallback else "cut_success"], 0, stats)
                    self.assertGreater(stats["branch_fallback" if fallback else "branch_success"], 0, stats)
                    if fallback:
                        self.assertGreater(stats["score_failures"], 0)
                    else:
                        self.assertEqual(stats["score_failures"], 0)
                finally:
                    candidate.freeProb()

    def test_standalone_solver_passes_existing_worker_and_export_guards(self):
        from milp_lab.worker import execute
        from milp_lab.exporter import _copy_model
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference = root / "reference"
            candidate = root / "candidate"
            reference.mkdir()
            candidate.mkdir()
            model_source = "from pyscipopt import Model\ndef build_model(params):\n    m=Model()\n    x=m.addVar(name='x',vtype='B')\n    m.setObjective(x,'maximize')\n    return m\n"
            for directory in (reference, candidate):
                (directory / "model.py").write_text(model_source)
                (directory / "domain.json").write_text('{"type":"object"}')
            (candidate / "solver.py").write_text(compile_policy(DEFAULT_POLICY))
            _copy_model(candidate, root / "exported")
            result = execute({"operation": "solve", "candidate_dir": str(root / "exported"), "reference_dir": str(reference),
                              "params": {}, "time_limit": 5, "gap_limit": 0, "seed": 0})
            self.assertEqual(result["status"], "optimal", result)
            self.assertTrue(result["feasible"], result)
            self.assertEqual(result["verification_errors"], [])
            self.assertEqual(result["objective"], 1.)


if __name__ == "__main__":
    unittest.main()
