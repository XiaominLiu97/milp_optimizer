"""Standalone SCIP worker. This is process isolation, not a hostile-code sandbox.

The file is intentionally self-contained so an exported solver can copy it without
installing the offline agent framework. Candidate Python code must be trusted.
"""
from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path
import sys
import time
import traceback
import uuid


RESERVED_PREFIXES = (
    "limits/", "randomization/", "numerics/", "parallel/", "timing/", "display/",
)
RESERVED_NAMES = {"lp/threads"}


def reserved_parameter(name: str) -> bool:
    return name.startswith(RESERVED_PREFIXES) or name in RESERVED_NAMES


def validate_settings(settings: dict) -> dict:
    if not isinstance(settings, dict):
        raise ValueError("settings.json must contain a flat object of SCIP parameters")
    for name, value in settings.items():
        if not isinstance(name, str) or reserved_parameter(name):
            raise ValueError(f"Evaluator-controlled SCIP parameter: {name}")
        if type(value) not in (bool, int, float, str):
            raise ValueError(f"SCIP setting {name} must be a scalar; nested settings are forbidden")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"SCIP setting {name} must be finite")
    return settings


def load_module(path: Path):
    if not path.is_file():
        raise ValueError(f"Missing model component: {path.name}")
    spec = importlib.util.spec_from_file_location(f"milp_component_{uuid.uuid4().hex}", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"Cannot load model component: {path.name}")
    module = importlib.util.module_from_spec(spec)
    # Local helper imports are intentionally supported for user model adapters.
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


def build_model(directory: Path, params: dict):
    from pyscipopt import Model

    module = load_module(directory / "model.py")
    builder = getattr(module, "build_model", None)
    if not callable(builder):
        raise ValueError("model.py must define build_model(params) -> pyscipopt.Model")
    # A model adapter must not mutate the shared parameter document.
    model = builder(json.loads(json.dumps(params, allow_nan=False)))
    if not isinstance(model, Model):
        raise ValueError("build_model must return a pyscipopt.Model")
    if int(model.getStage()) != 1:
        raise ValueError("build_model must return an untransformed model; do not solve or presolve")
    model.hideOutput()
    variables = model.getVars(transformed=False)
    names = [v.name for v in variables]
    if len(set(names)) != len(names):
        raise ValueError("All original SCIP variable names must be unique")
    return model


def controlled_parameters(model, *, time_limit: float, gap_limit: float, seed: int) -> dict:
    """Replace candidate-defined stopping/numerics/resource settings with defaults."""
    from pyscipopt import Model

    defaults_model = Model()
    defaults_model.hideOutput()
    defaults = defaults_model.getParams()
    defaults_model.freeProb()
    controlled = {k: v for k, v in defaults.items() if reserved_parameter(k)}
    controlled.update({
        "limits/time": time_limit,
        "limits/gap": gap_limit,
        "parallel/maxnthreads": 1,
        "parallel/minnthreads": 1,
        "lp/threads": 1,
        "randomization/randomseedshift": seed,
        "randomization/permutationseed": seed,
        "randomization/lpseed": seed,
        "display/verblevel": 0,
    })
    for name, value in controlled.items():
        if name in defaults:
            model.setParam(name, value)
    # Objective cutoffs are not ordinary SCIP parameters.
    infinity = model.infinity()
    model.setObjlimit(infinity if model.getObjectiveSense() == "minimize" else -infinity)
    return {k: model.getParam(k) for k in controlled if k in defaults}


def finite_number(value, model=None):
    if value is None:
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    if model is not None and abs(number) >= model.infinity():
        return None
    return number


def validate_values(values: dict, names: set[str]) -> dict[str, float]:
    if not isinstance(values, dict):
        raise ValueError("map_solution must return a dictionary")
    if set(values) != names:
        missing = sorted(names - set(values))[:10]
        extra = sorted(set(values) - names, key=str)[:10]
        raise ValueError(f"Solution variable mismatch: missing={missing}, extra={extra}")
    normalized = {}
    for name, value in values.items():
        if type(value) not in (int, float) or not math.isfinite(float(value)):
            raise ValueError(f"Solution value for {name} must be a finite number")
        normalized[name] = float(value)
    return normalized


def verify_solution(reference_dir: Path, params: dict, values: dict,
                    candidate_objective: float, candidate_sense: str) -> tuple[bool, float, list[str]]:
    """Rebuild and evaluate the immutable reference; never trust candidate validators."""
    from pyscipopt import Model

    reference = build_model(reference_dir, params)
    default_model = Model()
    default_model.hideOutput()
    for key, value in default_model.getParams().items():
        if key.startswith("numerics/"):
            reference.setParam(key, value)
    default_model.freeProb()
    errors = []
    if reference.getObjectiveSense() != candidate_sense:
        errors.append("Candidate objective sense differs from reference")
    variables = reference.getVars(transformed=False)
    values = validate_values(values, {v.name for v in variables})
    solution = reference.createOrigSol()
    for var in variables:
        value = values[var.name]
        if reference.isFeasLT(value, var.getLbOriginal()) or reference.isFeasGT(value, var.getUbOriginal()):
            errors.append(f"Original bound violation: {var.name}")
        if var.vtype() in ("BINARY", "INTEGER", "IMPLINT") and not reference.isFeasIntegral(value):
            errors.append(f"Original integrality violation: {var.name}")
        reference.setSolVal(solution, var, value)
    feasible = reference.checkSol(
        solution, printreason=False, completely=True, checkbounds=True,
        checkintegrality=True, checklprows=True, original=True,
    )
    if not feasible:
        errors.append("SCIP rejected the mapped solution against the original model")
    objective = float(reference.getSolObjVal(solution, original=True))
    if not math.isfinite(objective):
        errors.append("Non-finite reference objective")
    elif not math.isclose(objective, candidate_objective, rel_tol=1e-7, abs_tol=1e-6):
        errors.append(f"Objective mismatch: candidate={candidate_objective}, reference={objective}")
    reference.freeSol(solution)
    reference.freeProb()
    return not errors, objective, errors


def empty_result() -> dict:
    return {
        "status": "error", "objective": None, "objective_sense": None,
        "solution": {}, "mapped_solution": {}, "feasible": False,
        "verification_errors": [], "wall_time": 0.0, "solve_time": 0.0,
        "gap": None, "primal_bound": None, "dual_bound": None,
        "n_nodes": 0, "n_vars": 0, "n_cons": 0,
    }


def execute(request: dict) -> dict:
    """Solve one instance and independently check any returned incumbent.

    No-incumbent and infeasible outcomes do not certify model equivalence.
    The outer evaluator compares status/objectives against the baseline.
    """
    started = time.perf_counter()
    result = empty_result()
    model = None
    module = None
    phases = {}
    try:
        if request.get("operation", "solve") != "solve":
            raise ValueError("Unsupported worker operation")
        candidate_dir = Path(request["candidate_dir"]).resolve(strict=True)
        reference_dir = Path(request.get("reference_dir", str(candidate_dir))).resolve(strict=True)
        params = request["params"]
        if not isinstance(params, dict):
            raise ValueError("params must be a JSON object")
        json.dumps(params, allow_nan=False)
        time_limit = float(request["time_limit"])
        gap_limit = float(request.get("gap_limit", 0))
        seed = request.get("seed", 0)
        if not math.isfinite(time_limit) or time_limit <= 0:
            raise ValueError("time_limit must be positive and finite")
        if not math.isfinite(gap_limit) or gap_limit < 0:
            raise ValueError("gap_limit must be nonnegative and finite")
        if type(seed) is not int or seed < 0 or seed > 2147483647:
            raise ValueError("seed must be an integer between 0 and 2147483647")
        settings_path = candidate_dir / "settings.json"
        settings = validate_settings(json.loads(settings_path.read_text(encoding="utf-8"))) if settings_path.exists() else {}
        phase_start = time.perf_counter()
        model = build_model(candidate_dir, params)
        phases["build_seconds"] = time.perf_counter() - phase_start
        phase_start = time.perf_counter()
        if (candidate_dir / "solver.py").exists():
            module = load_module(candidate_dir / "solver.py")
            configure = getattr(module, "configure", None)
            if not callable(configure):
                raise ValueError("solver.py must define configure(model, params)")
            configure(model, json.loads(json.dumps(params, allow_nan=False)))
            if int(model.getStage()) != 1:
                raise ValueError("configure must not transform or solve the model")
        for name, value in settings.items():
            model.setParam(name, value)
        controlled = controlled_parameters(model, time_limit=time_limit, gap_limit=gap_limit, seed=seed)
        if request.get("collect_ldst"):
            from ldst_support.diagnostics import parameter_catalog
            from pyscipopt import Model
            defaults_model = Model()
            defaults_model.hideOutput()
            try:
                result["ldst_parameter_catalog"] = parameter_catalog(defaults_model, Path(request["scip_log_path"]).parent)
            finally:
                defaults_model.freeProb()
            model.hideOutput(False)
            model.setLogfile(request["scip_log_path"])
            model.setParam("display/verblevel", 4)
            model.setParam("display/freq", 100)
            controlled["display/verblevel"] = 4
            controlled["display/freq"] = 100
        objective_limit = model.getObjlimit()
        original_vars = model.getVars(transformed=False)
        if len({v.name for v in original_vars}) != len(original_vars):
            raise ValueError("Solver plugin introduced duplicate variable names")
        result.update(n_vars=len(original_vars), n_cons=model.getNConss(), objective_sense=model.getObjectiveSense())
        phases["configure_seconds"] = time.perf_counter() - phase_start
        phase_start = time.perf_counter()
        model.optimize()
        phases["optimize_seconds"] = time.perf_counter() - phase_start
        policy_stats = getattr(module, "MILP_EVO_STATS", None)
        if isinstance(policy_stats, dict):
            result["policy_stats"] = {
                key: policy_stats[key] for key in
                ("cut_calls", "cut_success", "cut_fallback", "branch_calls", "branch_success", "branch_fallback", "score_failures")
                if type(policy_stats.get(key)) is int and 0 <= policy_stats[key] <= 10**12}
        changed = [key for key, expected in controlled.items() if model.getParam(key) != expected]
        if changed:
            raise ValueError(f"Plugin changed evaluator-controlled parameters during solve: {changed[:10]}")
        if model.getObjlimit() != objective_limit:
            raise ValueError("Plugin changed the objective cutoff during solve")
        result.update(
            status=str(model.getStatus()).lower(), solve_time=float(model.getSolvingTime()),
            gap=finite_number(model.getGap(), model), primal_bound=finite_number(model.getPrimalbound(), model),
            dual_bound=finite_number(model.getDualbound(), model), n_nodes=int(model.getNNodes()),
        )
        if request.get("collect_ldst"):
            model.printStatistics()
            model.setLogfile(None)
            from ldst_support.diagnostics import diagnostics
            result["ldst_diagnostics"] = diagnostics(request["scip_log_path"], result, time_limit)
        if model.getNSols() > 0:
            phase_start = time.perf_counter()
            sol = model.getBestSol()
            values = validate_values({v.name: model.getSolVal(sol, v) for v in original_vars}, {v.name for v in original_vars})
            objective = float(model.getSolObjVal(sol, original=True))
            if not math.isfinite(objective):
                raise ValueError("Candidate objective must be finite")
            # Preserve the solved vector even if generated mapping code raises.
            result.update(objective=objective, solution=values)
            mapped = values.copy()
            if (candidate_dir / "mapping.py").exists():
                mapping = load_module(candidate_dir / "mapping.py")
                mapped = mapping.map_solution(json.loads(json.dumps(params)), values.copy())
            phases["extract_map_seconds"] = time.perf_counter() - phase_start
            phase_start = time.perf_counter()
            feasible, original_objective, errors = verify_solution(
                reference_dir, params, mapped, objective, result["objective_sense"],
            )
            result.update(mapped_solution=mapped, feasible=feasible,
                          original_objective=finite_number(original_objective), verification_errors=errors)
            phases["verify_seconds"] = time.perf_counter() - phase_start
    except Exception as exc:
        result.update(status="error", feasible=False, error=f"{type(exc).__name__}: {exc}")
        result["verification_errors"].append(result["error"])
    finally:
        if model is not None:
            try:
                model.freeProb()
            except Exception:
                pass
        result["wall_time"] = time.perf_counter() - started
        result["phase_times"] = phases
    return result


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: python -m milp_lab.worker request.json result.json", file=sys.stderr)
        return 2
    try:
        request = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        result = execute(request)
        Path(argv[1]).write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
