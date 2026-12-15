# Copyright (c) 2026 Alibaba Group.
# SPDX-License-Identifier: MIT

import math
import random
import tempfile
import time
from pathlib import Path

from .scip_cli import run_scip_script

try:
    import pyomo.environ as pyo
    from pyomo.opt import ProblemFormat
    _HAS_PYOMO = True
except Exception:
    pyo = None
    ProblemFormat = None
    _HAS_PYOMO = False

FAST_DEFAULT = True
EMPHASIS_DEFAULT = "feasibility"
SEPARATING_DEFAULT = "off"
STALLNODES_DEFAULT = 2000
DUALFEASTOL_DEFAULT = 1e-6
TIME_LIMIT_DEFAULT = 30.0
FEASTOL_DEFAULT = 1e-6
HEURISTICS_DEFAULT = "aggressive"
PRESOLVE_DEFAULT = "fast"
CONFLICT_DEFAULT = False
MIN_SAMPLES_DEFAULT = 8
K_FACTOR_DEFAULT = 0.15
X_LB_DEFAULT = 1.0001
X_UB_DEFAULT = 100000.0
PENALTY_DEFAULT = 10
THETA_WINDOW_DEFAULT = 5
ACCEPT_RATE_DEFAULT = 0.5
MAX_TRIALS_DEFAULT = 10
SAMPLES_DEFAULT = 25
RATIOS_DEFAULT = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
CAP_FACTOR_DEFAULT = 10.0


def format_est_time_value(value):
    if isinstance(value, (int, float)) and math.isfinite(value):
        return f"{value:.2f}"
    return "nan"


def format_est_time_ratio(value):
    if not (isinstance(value, (int, float)) and math.isfinite(value)):
        return "nan"
    s = f"{value:.2f}".rstrip("0").rstrip(".")
    return s[1:] if s.startswith("0") else s


def format_est_time_summary(path, status, solution_time, trunc_ratio, pred_ratio):
    return (
        f"file: {path} status: {status} solution_time: {format_est_time_value(solution_time)} "
        f"trunc_ratio: {format_est_time_value(trunc_ratio)} pred_ratio: {format_est_time_value(pred_ratio)}"
    )


def format_est_time_details(details):
    if not details:
        return ""
    lines = ["details:"]
    for key in sorted(details.keys()):
        if key == "samples_used":
            continue
        lines.append(f"  {key} = {details[key]}")
    samples = details.get("samples_used") or []
    if samples:
        lines.append("samples_used:")
        for i, s in enumerate(samples, 1):
            lines.append(
                f"  {i:02d}: t={s['t']} n={s['n']} left={s['left']} "
                f"g={s['g']} b_hat={s['b_hat']} log_b_hat={s['log_b_hat']} "
                f"abs_log_diff={s['abs_log_diff']}"
            )
    if details.get("early_return"):
        lines.append("calc: pred_time = solve_time (early return)")
        return "\n".join(lines)
    try:
        tau = float(details.get("tau"))
        theta = float(details.get("theta"))
        b_star = float(details.get("b_star"))
        n1 = float(details.get("n1"))
    except Exception:
        return "\n".join(lines)
    delta = max(b_star - n1, 0.0)
    pred = tau + theta * delta
    lines.append("calc:")
    lines.append(f"  tau = min(trunc_time, max_time) = {tau}")
    lines.append(f"  theta = (t1 - t0) / (n1 - n0) = {theta}")
    lines.append(f"  delta = max(b_star - n1, 0) = {delta}")
    lines.append(f"  pred_time = tau + theta * delta = {pred}")
    return "\n".join(lines)


def _parse_scip_solution(sol_path: Path):
    status = None
    obj = None
    vals = {}
    try:
        text = sol_path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        raise ValueError(f"Failed to read SCIP solution: {e}")
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        sl = s.lower()
        if sl.startswith("solution status:"):
            status = s.split(":", 1)[1].strip()
            continue
        if sl.startswith("objective value:"):
            try:
                obj = float(s.split(":", 1)[1].strip())
            except Exception:
                obj = None
            continue
        parts = s.split()
        if len(parts) >= 2:
            try:
                vals[parts[0]] = float(parts[1])
            except Exception:
                pass
    return status, obj, vals


def _solve_svb_cli(
    samp,
    *,
    x_lb,
    x_ub,
    b_lb,
    b_ub,
    k,
    penalty,
    time_limit,
    emphasis,
    heuristics,
    presolve,
    separating,
    conflict,
    stallnodes,
    feastol,
    dualfeastol,
    verbose,
):
    if not _HAS_PYOMO:
        raise ValueError("Pyomo not available; install pyomo to enable SVB fit")

    m = pyo.ConcreteModel()
    m.I = pyo.RangeSet(0, len(samp) - 1)
    n_map = {i: float(samp[i][1]) for i in range(len(samp))}
    left_map = {i: float(samp[i][2]) for i in range(len(samp))}
    g_map = {i: float(samp[i][5]) for i in range(len(samp))}
    m.n = pyo.Param(m.I, initialize=n_map)
    m.left = pyo.Param(m.I, initialize=left_map)
    m.g = pyo.Param(m.I, initialize=g_map)

    m.x = pyo.Var(bounds=(float(x_lb), float(x_ub)))
    m.b = pyo.Var(bounds=(float(b_lb), float(b_ub)))
    m.z = pyo.Var(m.I, bounds=(0.0, None))
    m.viol = pyo.Var(bounds=(0.0, None))

    def b_hat(m, i):
        g = float(m.g[i])
        if abs(g) > 1e-12:
            return m.n[i] + m.left[i] * (m.x ** g)
        return m.n[i] + m.left[i]

    def z1(m, i):
        return m.z[i] >= pyo.log(m.b) - pyo.log(b_hat(m, i))

    def z2(m, i):
        return m.z[i] >= pyo.log(b_hat(m, i)) - pyo.log(m.b)

    m.c1 = pyo.Constraint(m.I, rule=z1)
    m.c2 = pyo.Constraint(m.I, rule=z2)
    m.c3 = pyo.Constraint(expr=m.viol >= sum(m.z[i] for i in m.I) - float(k) * pyo.log(m.b))
    m.obj = pyo.Objective(expr=sum(m.z[i] for i in m.I) + float(penalty) * m.viol)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        nl_path = td / "svb.nl"
        sol_path = td / "svb.sol"
        m.write(nl_path, format=ProblemFormat.nl, io_options={"symbolic_solver_labels": True})

        cmds = [f"read {nl_path}"]
        if time_limit:
            cmds.append(f"set limits time {float(time_limit)}")
        if emphasis:
            cmds.append(f"set emphasis {emphasis}")
        used_set_menu = False
        if heuristics:
            cmds.extend([f"set heuristics", f"{heuristics}", ".."])
            used_set_menu = True
        if presolve:
            cmds.extend([f"set presolving", f"{presolve}", ".."])
            used_set_menu = True
        if separating:
            cmds.extend([f"set separating", f"{separating}", ".."])
            used_set_menu = True
        if conflict is not None:
            cmds.append(f"set conflict enable {'true' if conflict else 'false'}")
        if stallnodes is not None:
            cmds.append(f"set limits stallnodes {int(stallnodes)}")
        if feastol is not None:
            cmds.append(f"set numerics feastol {float(feastol)}")
        if dualfeastol is not None:
            cmds.append(f"set numerics dualfeastol {float(dualfeastol)}")
        cmds.append(f"set display verblevel {5 if verbose else 0}")
        if used_set_menu:
            cmds.append("..")
        cmds.append("optimize")
        cmds.append(f"write solution {sol_path}")
        cmds.append("quit")

        rc, out = run_scip_script(cmds)
        tail = out[-2000:] if isinstance(out, str) and len(out) > 2000 else out
        if rc != 0:
            raise ValueError(f"SCIP CLI failed (rc={rc})\n{tail}")
        if not sol_path.exists():
            raise ValueError(f"SCIP solution file missing.\n{tail}")
        status, obj, vals = _parse_scip_solution(sol_path)
        x_star = vals.get("x")
        b_star = vals.get("b")
        if x_star is None or b_star is None:
            keys = ", ".join(sorted(vals.keys())[:10])
            raise ValueError(f"SCIP solution missing x or b (vars: {keys})")
        # Accept non-optimal status if values are present; caller will validate via ratio checks.
        if not status or "optimal" not in str(status).lower():
            return float(x_star), float(b_star)
        return float(x_star), float(b_star)


def predict_time(log_data, *, trunc_time=float("inf"), samples=SAMPLES_DEFAULT,
                 min_samples=MIN_SAMPLES_DEFAULT, k_factor=K_FACTOR_DEFAULT,
                 x_lb=X_LB_DEFAULT, x_ub=X_UB_DEFAULT, penalty=PENALTY_DEFAULT,
                 theta_window=THETA_WINDOW_DEFAULT, accept_rate=ACCEPT_RATE_DEFAULT,
                 max_trials=MAX_TRIALS_DEFAULT, verbose=False, return_details=False,
                 soft_fail=True, soft_fail_value=1e12, warn=True,
                 cap_factor=CAP_FACTOR_DEFAULT):
    trunc_time_val = float(trunc_time) if isinstance(trunc_time, (int, float)) else float("nan")
    cap_factor_val = float(cap_factor) if isinstance(cap_factor, (int, float)) else float("nan")
    cap_time = None
    if math.isfinite(trunc_time_val) and trunc_time_val > 0 and math.isfinite(cap_factor_val) and cap_factor_val > 0:
        cap_time = trunc_time_val * cap_factor_val
    try:
        if not isinstance(log_data, dict) or "rows" not in log_data or "columns" not in log_data:
            msg = "log_data must be a dict from parse_scip_log"
            raise ValueError(msg)
        info = log_data.get("info") or {}

        details = {
            "trunc_time": trunc_time_val if math.isfinite(trunc_time_val) else trunc_time,
            "samples": samples,
            "min_samples": min_samples,
            "k_factor": k_factor,
            "x_lb": x_lb,
            "x_ub": x_ub,
            "penalty": penalty,
            "theta_window": theta_window,
            "accept_rate": accept_rate,
            "max_trials": max_trials,
            "cap_factor": cap_factor,
            "cap_time": cap_time,
            "cap_applied": False,
        }

        def _apply_cap(pred_value, detail_obj, where):
            pred_raw = float(pred_value)
            pred_out = pred_raw
            cap_applied = False
            if cap_time is not None and math.isfinite(pred_raw) and pred_raw > cap_time:
                pred_out = cap_time
                cap_applied = True
                if warn:
                    print(
                        "WARNING: predict_time capped at "
                        f"{cap_time:.6g} in {where} "
                        f"(raw={pred_raw:.6g}, tau={trunc_time_val:.6g}, factor={cap_factor_val:.6g})"
                    )
            if isinstance(detail_obj, dict):
                detail_obj["pred_time_raw"] = pred_raw
                detail_obj["cap_applied"] = cap_applied
                detail_obj["cap_time"] = cap_time
                if cap_applied:
                    detail_obj["cap_reason"] = "pred_time exceeds cap_factor * trunc_time"
            return float(pred_out)

        status = str(info.get("status", "")).lower()
        solve_time = info.get("solving_time")
        details.update({"status": status, "solve_time": solve_time})
        if solve_time is not None and ("solved" in status or "optimal" in status):
            if not math.isfinite(trunc_time_val) or solve_time <= trunc_time_val:
                details.update({
                    "status": status,
                    "solve_time": solve_time,
                    "early_return": True,
                })
                pred = _apply_cap(solve_time, details, "early_return")
                return (pred, details) if return_details else pred

        cols = [str(c).strip().lower() for c in log_data.get("columns", [])]
        rows = log_data.get("rows") or []
        def idx(*keys):
            for i, c in enumerate(cols):
                if any(k in c for k in keys):
                    return i
        it, inod, ileft, ipr, idu = idx("time"), idx("node"), idx("left"), idx("primal"), idx("dual")
        if ileft is None:
            msg = "left column missing; cannot compute u"
            raise ValueError(msg)
        if any(v is None for v in (it, inod, ipr, idu)) or not rows:
            msg = "required columns missing or no rows"
            raise ValueError(msg)

        times = [r[it] for r in rows if len(r) > it and math.isfinite(r[it])]
        max_time = max(times) if times else (solve_time if solve_time is not None else float("nan"))
        tau = trunc_time_val if math.isfinite(trunc_time_val) else max_time
        if math.isfinite(max_time):
            tau = min(tau, max_time)
        details.update({"max_time": max_time, "tau": tau})

        valid = []
        started = False
        for r in rows:
            if len(r) <= max(it, inod, ipr, idu):
                continue
            t, n, pr, du = r[it], r[inod], r[ipr], r[idu]
            if not all(math.isfinite(x) for x in (t, n, pr, du)) or t > tau:
                continue
            if not started and n <= 1:
                continue
            started = True
            left = r[ileft] if ileft < len(r) else float("nan")
            if not math.isfinite(left):
                continue
            valid.append((t, n, left, pr, du))
        if not valid:
            msg = f"no valid rows after filtering (rows={len(rows)} tau={tau} node>1_required=True left_required=True)"
            raise ValueError(msg)
        details["valid_rows"] = len(valid)

        final_primal = info.get("primal_bound")
        if not (isinstance(final_primal, (int, float)) and math.isfinite(final_primal)):
            msg = "final primal bound missing in summary"
            raise ValueError(msg)
        details["final_primal"] = float(final_primal)

        if not _HAS_PYOMO:
            msg = "Pyomo not available; install pyomo to enable SVB fit"
            raise ValueError(msg)
        n_valid = len(valid)
        nsamp = min(samples if samples > 0 else n_valid, n_valid)
        if n_valid < min_samples or nsamp < min_samples:
            msg = "insufficient rows after filtering"
            raise ValueError(msg)
        details.update({"n_valid": n_valid, "nsamp": nsamp})

        time_limit = TIME_LIMIT_DEFAULT; feastol = FEASTOL_DEFAULT
        heuristics = HEURISTICS_DEFAULT if FAST_DEFAULT else None
        presolve = PRESOLVE_DEFAULT if FAST_DEFAULT else None
        conflict = CONFLICT_DEFAULT if FAST_DEFAULT else None
        emphasis = EMPHASIS_DEFAULT; separating = SEPARATING_DEFAULT
        stallnodes = STALLNODES_DEFAULT; dualfeastol = DUALFEASTOL_DEFAULT

        details["svb_backend"] = "scip-cli"
        ar = float(accept_rate) if isinstance(accept_rate, (int, float)) and math.isfinite(accept_rate) and accept_rate > 0 else None
        mt = int(max_trials) if isinstance(max_trials, (int, float)) and max_trials >= 1 else 1
        def pick(seed):
            rnd = random.Random(seed); step = n_valid / nsamp; sel = []
            for i in range(nsamp):
                lo = int(i * step); hi = int((i + 1) * step)
                if hi <= lo: hi = min(lo + 1, n_valid)
                sel.append(valid[rnd.randrange(lo, hi)])
            sel.sort(key=lambda x: x[0]); return sel
        last_err = None
        candidate_preds = []
        for trial in range(mt):
            seed = 42 + trial
            sel = pick(seed)
            samp = [(t, n, left, final_primal, du, abs(final_primal - du)) for t, n, left, pr, du in sel]
            if len(samp) < min_samples:
                last_err = ValueError("insufficient samples for SVB fit"); continue
            n = len(samp); k = k_factor * n; b_lb = samp[-1][1] + samp[-1][2]
            if not (isinstance(b_lb, (int, float)) and math.isfinite(b_lb)) or b_lb <= 0:
                last_err = ValueError("invalid b_lb"); continue
            b_ub = 2.0 * b_lb

            try:
                x_star, b_star = _solve_svb_cli(
                    samp,
                    x_lb=x_lb, x_ub=x_ub, b_lb=b_lb, b_ub=b_ub,
                    k=k, penalty=penalty,
                    time_limit=time_limit,
                    emphasis=emphasis, heuristics=heuristics, presolve=presolve,
                    separating=separating, conflict=conflict,
                    stallnodes=stallnodes, feastol=feastol, dualfeastol=dualfeastol,
                    verbose=verbose,
                )
            except Exception as e:
                last_err = e
                continue
            w = min(theta_window, n)
            if w < 2:
                last_err = ValueError("insufficient samples for theta"); continue
            t0, n0 = samp[-w][0], samp[-w][1]
            t1, n1 = samp[-1][0], samp[-1][1]
            left1 = samp[-1][2]
            theta = (t1 - t0) / (n1 - n0) if n1 > n0 else 0.01
            pred = tau + theta * max(b_star - n1, 0.0)
            if not (isinstance(pred, (int, float)) and math.isfinite(pred)):
                last_err = ValueError("prediction not finite"); continue
            pred = pred if pred >= tau else tau
            candidate_preds.append(float(pred))
            if ar and tau / pred < ar:
                last_err = ValueError(f"prediction rejected (ratio={tau/pred:.3g} < {ar})"); continue
            # Per-sample reconstruction with fitted x and b for manual checking
            sample_details = []
            log_b = math.log(b_star)
            for t_i, n_i, left_i, pr_i, du_i, g_i in samp:
                if abs(g_i) > 1e-12:
                    b_hat = n_i + left_i * (x_star ** g_i)
                else:
                    b_hat = n_i + left_i
                log_b_hat = math.log(b_hat)
                sample_details.append({
                    "t": float(t_i),
                    "n": float(n_i),
                    "left": float(left_i),
                    "g": float(g_i),
                    "b_hat": float(b_hat),
                    "log_b_hat": float(log_b_hat),
                    "abs_log_diff": float(abs(log_b - log_b_hat)),
                })

            details.update({
                "trial": trial + 1,
                "trial_seed": seed,
                "k": float(k),
                "b_lb": b_lb,
                "b_ub": b_ub,
                "b_star": float(b_star),
                "log_b_star": float(log_b),
                "x_star": float(x_star),
                "est_nodes": float(b_star),
                "theta": float(theta),
                "t0": float(t0),
                "n0": float(n0),
                "t1": float(t1),
                "n1": float(n1),
                "left1": float(left1),
                "pred_time": float(pred),
                "samples_used": sample_details,
                "svb_solver": "scip-cli",
            })
            pred_capped = _apply_cap(pred, details, "svb_accept")
            details["pred_time"] = pred_capped
            return (pred_capped, details) if return_details else pred_capped
        if candidate_preds:
            best_pred = min(candidate_preds)
            details.update({
                "trial": mt,
                "fallback_pred": float(best_pred),
                "fallback_reason": "no accepted prediction; using min pred among trials",
            })
            pred_capped = _apply_cap(best_pred, details, "svb_fallback")
            details["pred_time"] = pred_capped
            return (pred_capped, details) if return_details else pred_capped
        msg = f"prediction rejected after {mt} trials"
        if last_err:
            msg += f" ({last_err})"
        raise ValueError(msg)
    except Exception as e:
        if soft_fail:
            if warn:
                print(f"WARNING: predict_time failed; returning {soft_fail_value:.3g}. Reason: {e}")
            fail_details = {
                "error": str(e),
                "soft_fail": True,
                "cap_factor": cap_factor,
                "cap_time": cap_time,
                "cap_applied": False,
            }
            pred = _apply_cap(soft_fail_value, fail_details, "soft_fail")
            return (pred, fail_details) if return_details else pred
        raise


def _is_solved(status):
    s = status.lower()
    if "time limit" in s:
        return False
    return "optimal" in s or "solved" in s


def _bounds_present_at_tau(log_data, tau):
    cols = [str(c).strip().lower() for c in log_data.get("columns", [])]
    rows = log_data.get("rows") or []

    def idx(*keys):
        for i, c in enumerate(cols):
            if any(k in c for k in keys):
                return i
        return None

    it, ipr, idu = idx("time"), idx("primal"), idx("dual")
    if any(v is None for v in (it, ipr, idu)):
        return False, False

    has_primal = False
    has_dual = False
    for r in rows:
        if len(r) <= max(it, ipr, idu):
            continue
        t = r[it]
        if not (isinstance(t, (int, float)) and math.isfinite(t) and t <= tau):
            continue
        pv, dv = r[ipr], r[idu]
        if isinstance(pv, (int, float)) and math.isfinite(pv):
            has_primal = True
        if isinstance(dv, (int, float)) and math.isfinite(dv):
            has_dual = True
    return has_primal, has_dual


def classify_case_from_log(log_data, tau):
    """
    Case rule (dynamic in tau):
      case 1: optimal/solved within tau
      case 2: not case 1, but feasible (primal bound present) by tau
      case 3: not case 1/2, but dual bound present by tau
      0: no case assigned
    """
    if not isinstance(log_data, dict):
        return 0
    info = log_data.get("info") or {}
    status = str(info.get("status", ""))
    solve_time = info.get("solving_time")
    solved_within_tau = (
        _is_solved(status)
        and isinstance(solve_time, (int, float))
        and math.isfinite(solve_time)
        and solve_time <= tau
    )
    if solved_within_tau:
        return 1

    has_primal, has_dual = _bounds_present_at_tau(log_data, tau)
    if has_primal:
        return 2
    if has_dual:
        return 3
    return 0


def _extract_nodes(log_data):
    info = log_data.get("info", {}) if isinstance(log_data, dict) else {}
    if "solving_nodes" in info:
        try:
            return int(info["solving_nodes"])
        except Exception:
            pass
    cols = log_data.get("columns") or []
    if not cols:
        return None
    node_idx = None
    for idx, col in enumerate(cols):
        if str(col).strip().lower() == "node":
            node_idx = idx
            break
    if node_idx is None:
        return None
    best = None
    for row in log_data.get("rows") or []:
        if len(row) <= node_idx:
            continue
        val = row[node_idx]
        if val is None or not math.isfinite(val):
            continue
        if best is None or val > best:
            best = val
    return int(best) if best is not None else None


def _fractions_from_args(args):
    if args.fractions:
        vals = []
        for part in args.fractions.split(","):
            part = part.strip()
            if not part:
                continue
            vals.append(float(part))
        return vals
    return [round(x / 10.0, 2) for x in range(1, 10)]


def _smape(pairs):
    vals = []
    for pred, actual in pairs:
        if not (math.isfinite(pred) and math.isfinite(actual)):
            continue
        denom = abs(pred) + abs(actual)
        if denom <= 0:
            continue
        vals.append(2.0 * abs(pred - actual) / denom)
    return float(sum(vals) / len(vals)) if vals else float("nan")


def _gmean_ratio(ratios):
    vals = [r for r in ratios if isinstance(r, (int, float)) and r > 0 and math.isfinite(r)]
    if not vals:
        return float("nan")
    return float(math.exp(sum(math.log(v) for v in vals) / len(vals)))


def _mean(vals):
    return float(sum(vals) / len(vals)) if vals else float("nan")


def _median(vals):
    if not vals:
        return float("nan")
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return float(s[mid])
    return float((s[mid - 1] + s[mid]) / 2.0)


def _run_retro(args, parse_scip_log):
    log_dir = args.log_dir
    if not log_dir.exists():
        raise SystemExit(f"log dir not found: {log_dir}")

    fractions = _fractions_from_args(args)
    a = float(args.accept_threshold)
    accept_rate = 1.0 / a if a > 0 else ACCEPT_RATE_DEFAULT

    total_logs = 0
    skipped_missing = 0
    skipped_time = 0
    skipped_status = 0
    skipped_nodes = 0
    records = []
    for path in sorted(log_dir.glob("*.log")):
        total_logs += 1
        log_data = parse_scip_log(path)
        info = log_data.get("info") or {}
        status = info.get("status")
        solve_time = info.get("solving_time")
        if not status or solve_time is None or not math.isfinite(solve_time):
            skipped_missing += 1
            continue
        if solve_time > args.tau:
            skipped_time += 1
            continue
        if not _is_solved(str(status)):
            skipped_status += 1
            continue
        nodes = _extract_nodes(log_data)
        if args.min_nodes is not None and (nodes is None or nodes < args.min_nodes):
            skipped_nodes += 1
            continue
        records.append(
            {
                "path": path,
                "data": log_data,
                "solve_time": float(solve_time),
                "status": str(status),
                "nodes": nodes,
            }
        )

    if not records:
        raise SystemExit("no solvable instances found")

    print(f"Logs scanned: {total_logs}")
    print(f"Solvable instances: {len(records)} (min_nodes={args.min_nodes})")
    print(f"Skipped missing status/time: {skipped_missing}")
    print(f"Skipped solve_time > tau: {skipped_time}")
    print(f"Skipped not solved/time-limit: {skipped_status}")
    if args.min_nodes is not None:
        print(f"Skipped by nodes: {skipped_nodes}")

    lines = [
        "ratio,method,total,success,coverage,smape,qscore,mean_ratio,median_ratio,mean_fit_s,median_fit_s"
    ]

    for frac in fractions:
        svb_preds = []
        svb_ratios = []
        svb_pairs = []
        svb_fit = []
        svb_success = 0

        details_handle = None
        if not args.no_details:
            args.details_dir.mkdir(parents=True, exist_ok=True)
            details_path = args.details_dir / f"svb_details_frac_{frac:.2f}.log"
            details_handle = details_path.open("w", encoding="utf-8")
            details_handle.write(
                f"fraction={frac:.2f} total={len(records)} min_nodes={args.min_nodes}\n\n"
            )

        try:
            for rec in records:
                sol = rec["solve_time"]
                tau = frac * sol
                log_data = rec["data"]

                # SVB prediction
                try:
                    t0 = time.time()
                    if details_handle:
                        pred, details = predict_time(
                            log_data,
                            trunc_time=tau,
                            accept_rate=accept_rate,
                            max_trials=args.max_trials,
                            cap_factor=args.cap_factor,
                            verbose=False,
                            return_details=True,
                        )
                    else:
                        pred = predict_time(
                            log_data,
                            trunc_time=tau,
                            accept_rate=accept_rate,
                            max_trials=args.max_trials,
                            cap_factor=args.cap_factor,
                            verbose=False,
                            return_details=False,
                        )
                        details = None
                    dt = time.time() - t0
                    if math.isfinite(pred):
                        svb_success += 1
                        svb_preds.append(float(pred))
                        svb_fit.append(dt)
                        ratio = float(pred) / sol
                        svb_ratios.append(ratio)
                        svb_pairs.append((float(pred), sol))
                    if details_handle:
                        trunc_ratio = tau / sol if sol else float("nan")
                        pred_ratio = pred / sol if sol else float("nan")
                        details_handle.write(
                            format_est_time_summary(
                                rec["path"],
                                rec["status"],
                                sol,
                                trunc_ratio,
                                pred_ratio,
                            )
                            + "\n"
                        )
                        details_text = format_est_time_details(details)
                        if details_text:
                            details_handle.write(details_text + "\n")
                        details_handle.write("\n")
                except Exception as exc:
                    if details_handle:
                        trunc_ratio = tau / sol if sol else float("nan")
                        details_handle.write(
                            format_est_time_summary(
                                rec["path"],
                                rec["status"],
                                sol,
                                trunc_ratio,
                                float("nan"),
                            )
                            + "\n"
                        )
                        details_handle.write(f"error: {exc}\n\n")

        finally:
            if details_handle:
                details_handle.close()

        total = len(records)
        svb_cov = svb_success / total if total else 0.0
        svb_smape = _smape(svb_pairs)
        svb_q = _gmean_ratio(svb_ratios)

        lines.append(
            f"{frac:.2f},svb,{total},{svb_success},{svb_cov:.4f},"
            f"{svb_smape:.6f},{svb_q:.6f},{_mean(svb_ratios):.6f},{_median(svb_ratios):.6f},"
            f"{_mean(svb_fit):.6f},{_median(svb_fit):.6f}"
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote results: {args.out}")

if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from utilities.logs import parse_scip_log

    ap = argparse.ArgumentParser(description="SVB time prediction from SCIP logs")
    ap.add_argument("path", nargs="?", help="log file or folder")
    ap.add_argument("--suffix", default=".out", help="file suffix filter for folders")
    ap.add_argument("--trunc_time", type=float, default=float("inf"))
    ap.add_argument(
        "--cap-factor",
        type=float,
        default=CAP_FACTOR_DEFAULT,
        help="Cap returned prediction at cap_factor * trunc_time (default: 10)",
    )
    ap.add_argument("--ratio_sweep", action="store_true")
    ap.add_argument("-n", type=int, default=0)
    ap.add_argument("--silent", action="store_true", help="suppress SCIP output for SVB fit")

    ap.add_argument("--retro", action="store_true", help="run retrospective accuracy on a log directory")
    ap.add_argument(
        "--log-dir",
        type=Path,
        default=Path("results/appendix/extrapolation_xml100"),
        help="Directory containing SCIP .log files",
    )
    ap.add_argument(
        "--tau",
        type=float,
        default=600.0,
        help="Time limit used for solvable set (default: 600)",
    )
    ap.add_argument(
        "--fractions",
        type=str,
        default="",
        help="Comma-separated truncation fractions (default: 0.1..0.9)",
    )
    ap.add_argument(
        "--accept-threshold",
        type=float,
        default=2.0,
        help="Accept if pred/tau <= a (default: 2.0)",
    )
    ap.add_argument(
        "--max-trials",
        type=int,
        default=MAX_TRIALS_DEFAULT,
        help="Max SVB trials (default: MAX_TRIALS_DEFAULT)",
    )
    ap.add_argument(
        "--min-nodes",
        type=int,
        default=1000,
        help="Minimum solving nodes to include (default: 1000)",
    )
    ap.add_argument(
        "--details-dir",
        type=Path,
        default=Path("results/appendix/extrapolation_xml100/summary/retro_details"),
        help="Directory for detailed SVB logs",
    )
    ap.add_argument(
        "--no-details",
        action="store_true",
        help="Skip detailed SVB logs",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=Path("results/appendix/extrapolation_xml100/summary/svb_retro_accuracy.csv"),
        help="Output CSV path",
    )
    a = ap.parse_args()

    if a.retro or a.fractions:
        _run_retro(a, parse_scip_log)
        raise SystemExit(0)

    if not a.path:
        ap.error("path is required unless --retro or --fractions is set")

    ratios = RATIOS_DEFAULT
    bins = [(0.3, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9)]
    cli_verbose = not a.silent
    kwargs = dict(
        trunc_time=a.trunc_time,
        cap_factor=a.cap_factor,
        samples=SAMPLES_DEFAULT,
        min_samples=MIN_SAMPLES_DEFAULT,
        k_factor=K_FACTOR_DEFAULT,
        x_lb=X_LB_DEFAULT,
        x_ub=X_UB_DEFAULT,
        penalty=PENALTY_DEFAULT,
        theta_window=THETA_WINDOW_DEFAULT,
        accept_rate=ACCEPT_RATE_DEFAULT,
        max_trials=MAX_TRIALS_DEFAULT,
        verbose=cli_verbose,
    )

    fmt = format_est_time_value
    fmt_ratio = format_est_time_ratio

    def gmean(vals):
        vs = [v for v in vals if isinstance(v, (int, float)) and v > 0 and math.isfinite(v)]
        return math.exp(sum(math.log(v) for v in vs) / len(vs)) if vs else float("nan")

    def stats(vals):
        vs = [v for v in vals if isinstance(v, (int, float)) and v > 0 and math.isfinite(v)]
        if not vs:
            return 0, float("nan"), float("nan"), float("nan"), 0, 0
        n = len(vs)
        avg = math.fsum(vs) / n
        std = math.sqrt(math.fsum((v - avg) ** 2 for v in vs) / n)
        gm = math.exp(math.fsum(math.log(v) for v in vs) / n)
        in1 = sum(1 for v in vs if 0.8 <= v <= 1.25)
        in2 = sum(1 for v in vs if 0.5 <= v <= 2.0)
        return n, gm, avg, std, in1, in2

    def bin_key(v):
        if not (isinstance(v, (int, float)) and math.isfinite(v)):
            return None
        for lo, hi in bins:
            if v >= lo and (v < hi or (hi == 0.9 and v <= hi)):
                return (lo, hi)
        return None

    def sweep_iter(data, sol):
        for r in ratios:
            try:
                if sol:
                    t0 = time.time()
                    pr = predict_time(
                        data, **{**kwargs, "trunc_time": sol * r, "return_details": False}
                    ) / sol
                    dt = time.time() - t0
                else:
                    pr = float("nan"); dt = float("nan")
            except Exception:
                pr = float("nan"); dt = float("nan")
            yield r, pr, dt

    def print_details(details):
        details_text = format_est_time_details(details)
        if details_text:
            print(details_text, flush=True)

    def run_one(p, *, with_details=False):
        data = parse_scip_log(p); info = data.get("info") or {}
        st = info.get("status"); sol = info.get("solving_time")
        tr = (a.trunc_time / sol) if sol else float("nan")
        bk = bin_key(tr)
        if not bk:
            return None, st, sol, tr, None, None, None
        if with_details:
            pred, details = predict_time(data, **{**kwargs, "return_details": True})
        else:
            pred = predict_time(data, **{**kwargs, "return_details": False})
            details = None
        pr = (pred / sol) if sol else float("nan")
        return pred, st, sol, tr, pr, bk, details

    p = Path(a.path)
    if a.ratio_sweep:
        if p.is_dir():
            t0 = time.time()
            errs = 0; last_err = None; agg = {r: [] for r in ratios}; tmap = {r: [] for r in ratios}
            files = [f for f in sorted(p.iterdir()) if f.is_file() and (not a.suffix or f.suffix == a.suffix)]
            if a.n > 0 and len(files) > a.n:
                random.seed(42); files = random.sample(files, a.n)
            for f in files:
                if f.is_file() and (not a.suffix or f.suffix == a.suffix):
                    try:
                        data = parse_scip_log(f); sol = (data.get("info") or {}).get("solving_time")
                        if not sol or not math.isfinite(sol):
                            raise ValueError("missing solve_time")
                        rs = [fmt_ratio(r) for r in ratios]; rtag = f"r[{', '.join(rs)}]"
                        print(f"file: {f} solution_time: {fmt(sol)} {rtag} : [", end="", flush=True)
                        first = True
                        for _, pr, dt in sweep_iter(data, sol):
                            if not first:
                                print(", ", end="")
                            print(fmt(pr), end="", flush=True); first = False
                            if isinstance(pr, (int, float)) and pr > 0 and math.isfinite(pr):
                                agg[r].append(pr)
                                if isinstance(dt, (int, float)) and dt > 0 and math.isfinite(dt):
                                    tmap[r].append(dt)
                        print("]")
                    except Exception as e:
                        print()
                        errs += 1; last_err = e
            for r in ratios:
                n, gm, avg, std, in1, in2 = stats(agg[r])
                tgm = gmean(tmap[r]) if tmap[r] else float("nan")
                in1s = f"{in1}/{n}={int(round(100*in1/n))}%" if n else "null"
                in2s = f"{in2}/{n}={int(round(100*in2/n))}%" if n else "null"
                print(f"ratio: {fmt(r)} count: {n} gmean: {fmt(gm) if n else 'null'} "
                      f"avg: {fmt(avg) if n else 'null'} std: {fmt(std) if n else 'null'} "
                      f"in[0.8,1.25]: {in1s} in[0.5,2]: {in2s} t_gmean: {fmt(tgm) if math.isfinite(tgm) else 'null'}")
            print(f"total_time: {fmt(time.time() - t0)}")
            if errs:
                msg = f"errors: {errs}" + (f" last: {last_err}" if last_err else "")
                raise SystemExit(msg)
        elif p.is_file():
            try:
                data = parse_scip_log(p); info = data.get("info") or {}
                sol = info.get("solving_time")
                if not sol or not math.isfinite(sol):
                    raise ValueError("missing solve_time")
                rs = [fmt_ratio(r) for r in ratios]; rtag = f"r[{', '.join(rs)}]"
                print(f"file: {p} solution_time: {fmt(sol)} {rtag} : [", end="", flush=True)
                first = True
                for _, pr, _ in sweep_iter(data, sol):
                    if not first:
                        print(", ", end="")
                    print(fmt(pr), end="", flush=True); first = False
                print("]")
            except Exception as e:
                raise SystemExit(str(e))
        else:
            raise SystemExit(f"not found: {p}")
    elif p.is_dir():
        errs = 0; preds = []; bmap = {b: [] for b in bins}; seen = 0; last_err = None
        for f in sorted(p.iterdir()):
            if f.is_file() and (not a.suffix or f.suffix == a.suffix):
                try:
                    pred, st, sol, tr, pr, bk, details = run_one(f, with_details=cli_verbose)
                    if not bk:
                        continue
                    print(format_est_time_summary(f, st, sol, tr, pr))
                    if cli_verbose:
                        print_details(details)
                    if isinstance(pr, (int, float)) and pr > 0 and math.isfinite(pr):
                        preds.append(pr); bmap[bk].append(pr); seen += 1
                        if seen % 10 == 0:
                            for lo, hi in bins:
                                vals = bmap[(lo, hi)]
                                print(f"bin_{lo:.1f}-{hi:.1f}: {len(vals)}, {fmt(gmean(vals)) if vals else 'null'}")
                except Exception as e:
                    errs += 1; last_err = e
        if preds:
            for lo, hi in bins:
                vals = bmap[(lo, hi)]
                print(f"bin_{lo:.1f}-{hi:.1f}: {len(vals)}, {fmt(gmean(vals)) if vals else 'null'}")
        if errs:
            msg = f"errors: {errs}" + (f" last: {last_err}" if last_err else "")
            raise SystemExit(msg)
    elif p.is_file():
        try:
            pred, st, sol, tr, pr, bk, details = run_one(p, with_details=cli_verbose)
            if not bk:
                print(f"file: {p} status: {st} solution_time: {fmt(sol)} trunc_ratio: {fmt(tr)} skipped: out_of_range")
                raise SystemExit("out_of_range")
            print(format_est_time_summary(p, st, sol, tr, pr))
            if cli_verbose:
                print_details(details)
        except Exception as e:
            raise SystemExit(str(e))
    else:
        raise SystemExit(f"not found: {p}")
