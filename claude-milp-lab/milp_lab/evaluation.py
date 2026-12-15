"""Empirical gates. Passing these is not a proof of model-family equivalence."""
import math


def target_met(row, gap_limit):
    if row.get("error") or row.get("verification_errors"):
        return False
    if row.get("status") == "infeasible":
        return True
    if not row.get("feasible"):
        return False
    if gap_limit == 0:
        return row.get("status") == "optimal"
    gap = row.get("gap")
    return row.get("status") == "optimal" or (gap is not None and gap <= gap_limit + 1e-9)


def compare(baseline, candidate, config):
    reasons = []
    if len(baseline) != len(candidate) or not baseline:
        return {"eligible": False, "speedup": None, "selection_score": 0.0, "reasons": ["Missing paired measurements"]}
    base_costs, cand_costs = [], []
    censored = []
    proof_required = config["gap_limit"] == 0
    for before, after in zip(baseline, candidate):
        label = f"{before.get('instance_id')} seed={before.get('seed')}"
        if (before.get("instance_id"), before.get("seed")) != (after.get("instance_id"), after.get("seed")):
            reasons.append(f"{label}: unpaired measurements")
        if before.get("error") or before.get("verification_errors"):
            reasons.append(f"{label}: reference run failed validation")
        if before.get("status") in {"unbounded", "inforunbd", "unknown", "error", "timeout"}:
            reasons.append(f"{label}: reference status does not support a specialization claim")
        if after.get("error") or after.get("verification_errors"):
            reasons.append(f"{label}: execution or original-model validation failed")
        policy_stats = after.get("policy_stats")
        if isinstance(policy_stats, dict) and policy_stats.get("score_failures", 0):
            reasons.append(f"{label}: evolved scoring policy failed and fell back to SCIP")
        if after.get("status") == "infeasible":
            if before.get("status") != "infeasible":
                reasons.append(f"{label}: unverified infeasibility claim")
        elif not after.get("feasible"):
            reasons.append(f"{label}: no verified feasible candidate solution")
        if before.get("status") == "infeasible" and after.get("status") != "infeasible":
            reasons.append(f"{label}: incompatible feasibility status")
        b, c = before.get("objective"), after.get("objective")
        sense = before.get("objective_sense")
        if b is not None and c is not None:
            tolerance = 1e-6 * max(1.0, abs(b), abs(c))
            if sense != after.get("objective_sense"):
                reasons.append(f"{label}: objective sense changed")
            direction = -1 if sense == "maximize" else 1
            if direction * (c - b) > tolerance:
                reasons.append(f"{label}: candidate incumbent is worse")
            if before.get("status") == "optimal" and abs(c - b) > tolerance:
                reasons.append(f"{label}: objective differs from reference optimum")
        if target_met(before, config["gap_limit"]) and not target_met(after, config["gap_limit"]):
            reasons.append(f"{label}: lost target-gap/optimality attainment")
        if proof_required:
            # Paired infeasibility proofs are correctness checks, not times to an optimum.
            if after.get("status") == before.get("status") == "infeasible":
                continue
            if after.get("status") != "optimal" or not target_met(after, 0):
                reasons.append(f"{label}: candidate did not prove optimality")
                continue
            # At a SCIP time limit we only observed a period WITHOUT a proof.
            # Use at most the actual solve time for selection, never as a measured ratio.
            if before.get("status") != "optimal" or not target_met(before, 0):
                elapsed = before.get("solve_time")
                ct = after.get("process_wall_time")
                if (before.get("status") == "timelimit" and isinstance(elapsed, (int, float))
                        and math.isfinite(elapsed) and elapsed > 0 and isinstance(ct, (int, float))
                        and math.isfinite(ct) and ct > 0):
                    floor = min(elapsed, config["time_limit"])
                    censored.append((floor, ct))
                    if ct > max(floor, 0.01) * config["max_slowdown"]:
                        reasons.append(f"{label}: cannot confirm slowdown limit against censored reference")
                else:
                    reasons.append(f"{label}: no comparable reference proof time or measured timeout")
                continue
        penalty = config["time_limit"] * 10.0
        bt = before.get("process_wall_time", before["wall_time"]) if target_met(before, config["gap_limit"]) else penalty
        ct = after.get("process_wall_time", after["wall_time"]) if target_met(after, config["gap_limit"]) else penalty
        base_costs.append(max(bt, 1e-6))
        cand_costs.append(max(ct, 1e-6))
        if ct > max(bt, 0.01) * config["max_slowdown"]:
            reasons.append(f"{label}: exceeds per-instance slowdown limit")
    # Include interpreter startup, construction, solve and independent verification.
    def ratio(pairs):
        return math.exp(sum(math.log((a + 0.1) / (b + 0.1)) for a, b in pairs) / len(pairs))

    paired = list(zip(base_costs, cand_costs))
    speedup = ratio(paired) if paired else None
    selection_score = ratio(paired + censored) if paired or censored else 0.0
    if not paired and not censored:
        reasons.append("No proof timings available for comparison")
    elif selection_score < config["min_speedup"] or (speedup is not None and speedup < config["min_speedup"]):
        reasons.append("Speedup evidence below configured threshold")
    return {"eligible": not reasons, "speedup": speedup, "reasons": reasons,
            "selection_score": selection_score, "censored_pairs": len(censored),
            "selection_basis": ("shifted geometric mean using observed reference solve time capped at the limit for censored pairs"
                                if censored else "paired cost ratio"),
            "timed_pairs": len(paired), "total_pairs": len(baseline),
            "metric": ("paired shifted geometric mean of process wall time for proven optima"
                       if proof_required else "paired shifted geometric mean of process wall time; unmet target penalized at 10x solve limit"),
            "assurance": "empirical_only"}
