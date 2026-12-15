# Copyright (c) 2026 Alibaba Group.
# SPDX-License-Identifier: MIT

import math
import random
import tempfile
import time
from pathlib import Path

_HAS_PYOMO = True  # Native PySCIPOpt backend.

FAST_DEFAULT = True
EMPHASIS_DEFAULT = "feasibility"
SEPARATING_DEFAULT = "off"
STALLNODES_DEFAULT = 2000
DUALFEASTOL_DEFAULT = 1e-6
TIME_LIMIT_DEFAULT = 2.0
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
MAX_TRIALS_DEFAULT = 2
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


def _solve_svb_cli(samp, *, x_lb, x_ub, b_lb, b_ub, k, penalty, time_limit, **options):
    """Upstream SVB fit, expressed through the installed native SCIP API."""
    from pyscipopt import Model, log, quicksum
    model = Model("ldst-completion-fit")
    model.hideOutput()
    try:
        model.setParam("limits/time", time_limit)
        model.setParam("parallel/maxnthreads", 1)
        model.setParam("lp/threads", 1)
        model.setParam("randomization/randomseedshift", 42)
        x = model.addVar("x", lb=x_lb, ub=x_ub)
        b = model.addVar("b", lb=b_lb, ub=b_ub)
        z = [model.addVar(lb=0) for _ in samp]
        violation = model.addVar(lb=0)
        for i, (_, n, left, _, _, g) in enumerate(samp):
            predicted = n + left * (x ** float(g)) if abs(g) > 1e-12 else n + left
            model.addCons(z[i] >= log(b) - log(predicted))
            model.addCons(z[i] >= log(predicted) - log(b))
        model.addCons(violation >= quicksum(z) - k * log(b))
        model.setObjective(quicksum(z) + penalty * violation)
        model.optimize()
        if model.getNSols() == 0:
            raise ValueError("Native SVB fit has no solution within its budget")
        return model.getVal(x), model.getVal(b)
    finally:
        model.freeProb()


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

        details["svb_backend"] = "pyscipopt"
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
                "svb_solver": "pyscipopt",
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

