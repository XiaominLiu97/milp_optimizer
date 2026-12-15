"""Compile bounded scoring expressions into fixed, native SCIP callbacks.

The policy is a deliberately small language, not arbitrary Python. Generated
solver.py replaces the parent's configure hook; it does not merge heuristics.
Cut/branch actions remain in the trusted wrapper, never in generated scores.
"""
from __future__ import annotations

import ast
import hashlib
import math
import re


CUT_FEATURES = ("efficacy", "objparallelism", "intsupport", "nnz", "depth", "root",
                "ncuts", "nforcedcuts", "max_selected")
BRANCH_FEATURES = ("fractionality", "lp_value", "pseudocost", "locks_up", "locks_down",
                   "objcoef", "is_binary", "is_integer", "depth", "root", "ncandidates")
FEATURES = {"cut_score": CUT_FEATURES, "branch_score": BRANCH_FEATURES}
DEFAULT_POLICY = '''def cut_score(features):
    return features["efficacy"] + 0.1 * features["objparallelism"]

def branch_score(features):
    return features["pseudocost"] + 0.1 * features["fractionality"]
'''
baseline_policy_source = DEFAULT_POLICY
MAX_SOURCE_BYTES = 50_000
MAX_AST_NODES = 1800
MATH_FUNCTIONS = {"sqrt", "log", "log1p", "exp", "tanh"}
NUMERIC_FUNCTIONS = {"abs", "min", "max", "float"}
POLICY_CONTRACT = {
    "functions": ["cut_score(features)", "branch_score(features)"],
    "features": {name: list(features) for name, features in FEATURES.items()},
    "feature_notes": {
        "intsupport": "integer column count / max(1, nnz)",
        "fractionality": "min(frac(LP value), 1-frac(LP value)), at most 0.5",
        "pseudocost": "SCIP getVarPseudocostScore at the candidate LP value",
        "objcoef": "signed SCIP variable objective coefficient",
        "root": "1.0 at root, otherwise 0.0",
        "is_binary/is_integer": "separate indicators for BINARY and INTEGER variable types",
    },
    "values": "All supplied feature values are finite floats; maximize returned finite score; stable ties.",
    "grammar": "Exactly two undecorated functions(features), optional docstrings, numeric local assignments, if/else, return. "
               "Use literal features['name'] or features.get('name', numeric_default), finite numeric constants <=1e100, "
               "+ - * / %, comparisons, and/or/not, conditional expressions. No annotations, imports, loops, "
               "comprehensions, containers, recursion, globals, model access, IO or arbitrary attributes.",
    "builtin_calls": sorted(NUMERIC_FUNCTIONS),
    "math_calls": ["math." + name for name in sorted(MATH_FUNCTIONS)],
    "limits": {"source_bytes": MAX_SOURCE_BYTES, "ast_nodes": MAX_AST_NODES,
               "expression_depth": 40, "statement_depth": 16},
    "failure": "Any score exception or nonfinite result falls back to SCIP's next selector/branching rule.",
    "replacement": "The compiled solver.py replaces the parent's entire configure hook; existing hooks are not merged.",
}


class _PolicyValidator:
    def __init__(self, function):
        self.features = set(FEATURES[function])
        self.used = set()

    def feature(self, node):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or node.value not in self.features:
            raise ValueError("Unknown feature; use a documented literal feature name")
        self.used.add(node.value)

    def expression(self, node, names, depth=0):
        if depth > 40:
            raise ValueError("Policy expression nesting exceeds 40")
        visit = lambda child: self.expression(child, names, depth + 1)
        if isinstance(node, ast.Constant):
            if type(node.value) not in (int, float, bool):
                raise ValueError("Only finite numeric constants are allowed in scores")
            try:
                valid = math.isfinite(node.value) and abs(node.value) <= 1e100
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError("Numeric constants must be finite with magnitude <= 1e100")
        elif isinstance(node, ast.Name):
            if node.id not in names:
                raise ValueError(f"Unknown numeric local: {node.id}")
        elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "features":
            self.feature(node.slice)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod)):
            visit(node.left)
            visit(node.right)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
            visit(node.operand)
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            for value in node.values:
                visit(value)
        elif isinstance(node, ast.Compare) and all(isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)) for op in node.ops):
            visit(node.left)
            for value in node.comparators:
                visit(value)
        elif isinstance(node, ast.IfExp):
            visit(node.test)
            visit(node.body)
            visit(node.orelse)
        elif isinstance(node, ast.Call) and not node.keywords:
            if (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "features" and node.func.attr == "get" and len(node.args) in (1, 2)):
                self.feature(node.args[0])
                if len(node.args) == 2:
                    visit(node.args[1])
                return
            if isinstance(node.func, ast.Name) and node.func.id in NUMERIC_FUNCTIONS:
                valid = 2 <= len(node.args) <= 8 if node.func.id in {"min", "max"} else len(node.args) == 1
            elif (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                  and node.func.value.id == "math" and node.func.attr in MATH_FUNCTIONS):
                valid = len(node.args) == 1
            else:
                valid = False
            if not valid:
                raise ValueError("Only bounded numeric builtin/math calls are permitted")
            for argument in node.args:
                visit(argument)
        else:
            raise ValueError(f"Unsupported score expression: {type(node).__name__}")

    def statements(self, body, names=None, depth=0):
        if depth > 16:
            raise ValueError("Policy statement nesting exceeds 16")
        names = set(names or ())
        for index, node in enumerate(body):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and index == 0:
                continue  # Harmless documentation, still counted in size/AST limits.
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                target = node.targets[0].id
                if (not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", target)
                        or target in {"features", "math", *NUMERIC_FUNCTIONS, *FEATURES}):
                    raise ValueError("Assignments may only create numeric local variables")
                self.expression(node.value, names)
                names.add(target)
            elif isinstance(node, ast.Return) and node.value is not None:
                self.expression(node.value, names)
            elif isinstance(node, ast.If):
                self.expression(node.test, names)
                left = self.statements(node.body, names, depth + 1)
                right = self.statements(node.orelse, names, depth + 1)
                names.update(left & right)
            else:
                raise ValueError(f"Unsupported policy statement: {type(node).__name__}; loops/imports/IO are forbidden")
        return names


def _validated_tree(source):
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("Policy must be nonempty Python source <= 50000 bytes")
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError) as exc:
        raise ValueError(f"Invalid policy syntax: {exc}") from None
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_AST_NODES:
        raise ValueError("Policy AST exceeds 1800 nodes")
    body = list(tree.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    if len(body) != 2 or any(not isinstance(node, ast.FunctionDef) for node in body) or {node.name for node in body} != set(FEATURES):
        raise ValueError("Policy must define exactly cut_score(features) and branch_score(features)")
    used = {}
    for function in body:
        args = function.args
        if (len(args.args) != 1 or args.args[0].arg != "features" or args.args[0].annotation
                or args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults
                or function.decorator_list or function.returns or function.type_comment
                or getattr(function, "type_params", [])):
            raise ValueError("Score functions take only features, with no decorators/defaults/annotations")
        if not any(isinstance(node, ast.Return) for node in ast.walk(function)):
            raise ValueError("Each score function needs a numeric return")
        validator = _PolicyValidator(function.name)
        validator.statements(function.body)
        used[function.name] = sorted(validator.used)
    return tree, {"version": 1, "ast_nodes": len(nodes), "source_bytes": len(source.encode("utf-8")),
                  "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(), "features": used,
                  "action_space": "rank_existing_cuts_and_priority_lp_branch_candidates",
                  "replaces_solver_hook": True}


def validate_policy(source):
    """Return a JSON-safe descriptor; invalid or unrestricted code raises ValueError."""
    return _validated_tree(source)[1]


class _FloatConstants(ast.NodeTransformer):
    def visit_Constant(self, node):
        # Even repeated local multiplication cannot build huge Python integers.
        if type(node.value) is int:
            node.value = float(node.value)
        return node

    def visit_Assign(self, node):
        self.generic_visit(node)
        # Comparisons also produce bools; converting every local prevents a
        # sequence of bool arithmetic/repeated squaring from growing big ints.
        node.value = ast.Call(func=ast.Name(id="float", ctx=ast.Load()), args=[node.value], keywords=[])
        return node


def compile_policy(source):
    """Return a standalone solver.py; no Lab dependency or model/IO access in scores."""
    tree, _ = _validated_tree(source)
    normalized = ast.unparse(_FloatConstants().visit(tree))
    return _HEADER + normalized + "\n\n" + _WRAPPER


_HEADER = '''"""Generated bounded joint SCIP cut-selection/branching policy.
This file replaces the previous solver.py configure hook; it does not merge it.
Official APIs: https://pyscipopt.readthedocs.io/en/latest/tutorials/cutselector.html
https://pyscipopt.readthedocs.io/en/latest/tutorials/branchrule.html
"""
import math
from pyscipopt import Branchrule, SCIP_RESULT
from pyscipopt.scip import Cutsel

'''

_WRAPPER = '''_POLICY_STATS = {"cut_calls": 0, "cut_success": 0, "cut_fallback": 0,
                 "branch_calls": 0, "branch_success": 0, "branch_fallback": 0, "score_failures": 0}
MILP_EVO_STATS = _POLICY_STATS


def _finite_feature(value):
    value = float(value)
    return value if math.isfinite(value) else 0.0


def _score(function, features):
    try:
        value = function(features)
        if type(value) not in (int, float, bool) or not math.isfinite(value):
            raise ValueError("Policy returned a non-finite or non-numeric score")
        return float(value)
    except Exception:
        _POLICY_STATS["score_failures"] += 1
        raise


class _PolicyCutsel(Cutsel):
    def cutselselect(self, cuts, forcedcuts, root, maxnselectedcuts):
        _POLICY_STATS["cut_calls"] += 1
        try:
            scores = []
            depth = self.model.getDepth()
            for cut in cuts:
                nnz = cut.getNNonz()
                features = {"efficacy": self.model.getCutEfficacy(cut),
                            "objparallelism": self.model.getRowObjParallelism(cut),
                            "intsupport": self.model.getRowNumIntCols(cut) / max(1, nnz),
                            "nnz": nnz, "depth": depth, "root": root,
                            "ncuts": len(cuts), "nforcedcuts": len(forcedcuts),
                            "max_selected": maxnselectedcuts}
                scores.append(_score(cut_score, {key: _finite_feature(value) for key, value in features.items()}))
            ranking = sorted(range(len(cuts)), key=lambda index: (-scores[index], index))
            selected = min(len(cuts), max(0, int(maxnselectedcuts)))
        except Exception:
            _POLICY_STATS["cut_fallback"] += 1
            return {"cuts": cuts, "nselectedcuts": 0, "result": SCIP_RESULT.DIDNOTFIND}
        _POLICY_STATS["cut_success"] += 1
        # Only reorder the supplied optional cuts. Forced cuts remain untouched.
        return {"cuts": [cuts[index] for index in ranking], "nselectedcuts": selected,
                "result": SCIP_RESULT.SUCCESS}


class _PolicyBranchrule(Branchrule):
    def branchexeclp(self, allowaddcons):
        _POLICY_STATS["branch_calls"] += 1
        try:
            variables, values, fractions, ncands, npriority, nimplicit = self.model.getLPBranchCands()
            count = min(npriority, ncands, len(variables), len(values), len(fractions))
            if count <= 0:
                raise ValueError("No eligible priority LP candidates")
            scores = []
            depth = self.model.getDepth()
            for index in range(count):
                variable = variables[index]
                fraction = fractions[index]
                features = {"fractionality": min(fraction, 1.0 - fraction), "lp_value": values[index],
                            "pseudocost": self.model.getVarPseudocostScore(variable, values[index]),
                            "locks_up": variable.getNLocksUp(), "locks_down": variable.getNLocksDown(),
                            "objcoef": variable.getObj(), "is_binary": variable.vtype() == "BINARY",
                            "is_integer": variable.vtype() == "INTEGER", "depth": depth,
                            "root": depth == 0, "ncandidates": count}
                scores.append(_score(branch_score, {key: _finite_feature(value) for key, value in features.items()}))
            best = max(range(count), key=lambda index: scores[index])
        except Exception:
            _POLICY_STATS["branch_fallback"] += 1
            return {"result": SCIP_RESULT.DIDNOTRUN}
        # Keep native side effects outside the scoring fallback: a native SCIP
        # error after creating children must abort, not silently branch twice.
        self.model.branchVar(variables[best])
        _POLICY_STATS["branch_success"] += 1
        return {"result": SCIP_RESULT.BRANCHED}

    def branchexecext(self, allowaddcons):
        return {"result": SCIP_RESULT.DIDNOTRUN}

    def branchexecps(self, allowaddcons):
        return {"result": SCIP_RESULT.DIDNOTRUN}


def configure(model, params):
    for key in _POLICY_STATS:
        _POLICY_STATS[key] = 0
    model.includeCutsel(_PolicyCutsel(), "milpevo_cut", "Bounded learned cut ranking", 10000000)
    model.includeBranchrule(_PolicyBranchrule(), "milpevo_branch", "Bounded learned LP candidate ranking",
                            priority=10000000, maxdepth=-1, maxbounddist=1.0)
'''
