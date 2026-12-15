"""Deterministic experiment controller around independently prompted Claude agents."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import platform
import sys
import threading
import uuid

import jsonschema

from .evaluation import compare
from .storage import apply_proposal, copy_candidate, fingerprint, read_json, sources, write_json

DEFAULTS = {
    "rounds": 3, "parallel_agents": 3, "time_limit": 30.0,
    "gap_limit": 0.0, "seeds": [0, 1], "min_speedup": 1.05,
    "max_slowdown": 2.0, "no_improvement_patience": 0, "mapping_repair_attempts": 0, "claude": {},
}


def load_config(path=None):
    return validate_config(read_json(path) if path else {})


def validate_config(supplied):
    config = dict(DEFAULTS)
    if not isinstance(supplied, dict) or set(supplied) - set(DEFAULTS):
        raise ValueError("Unknown configuration fields")
    config.update(supplied)
    if not isinstance(config["claude"], dict):
        raise ValueError("claude configuration must be an object")
    from .agents import ClaudeBackend
    ClaudeBackend(config["claude"])  # validate budgets/secret placement before saving snapshots
    if type(config["rounds"]) is not int or not 1 <= config["rounds"] <= 20:
        raise ValueError("rounds must be 1..20")
    if type(config["no_improvement_patience"]) is not int or not 0 <= config["no_improvement_patience"] <= 20:
        raise ValueError("no_improvement_patience must be 0..20; zero disables early stopping")
    if type(config['mapping_repair_attempts']) is not int or not 0 <= config['mapping_repair_attempts'] <= 3:
        raise ValueError('mapping_repair_attempts must be 0..3')
    if not isinstance(config["parallel_agents"], int) or not 1 <= config["parallel_agents"] <= 8:
        raise ValueError("parallel_agents must be 1..8")
    for key in ("time_limit", "gap_limit", "min_speedup", "max_slowdown"):
        if type(config[key]) not in (int, float) or not math.isfinite(config[key]):
            raise ValueError(f"{key} must be a finite number")
    if not 0 < config["time_limit"] <= 86400 or not 0 <= config["gap_limit"] < 1:
        raise ValueError("Invalid solve limit or target gap")
    if not config["seeds"] or any(type(s) is not int or not 0 <= s < 2**31 for s in config["seeds"]):
        raise ValueError("seeds must be a nonempty list of nonnegative integers")
    if len(set(config["seeds"])) != len(config["seeds"]):
        raise ValueError("seeds must be unique")
    if config["min_speedup"] < 1 or config["max_slowdown"] < 1:
        raise ValueError("min_speedup and max_slowdown must be >= 1")
    return config


def agent_metrics(rows):
    """Avoid sending huge incumbent vectors to the model; preserve full evidence on disk."""
    return [{key: value for key, value in row.items()
             if key not in {"solution", "mapped_solution", "stdout", "stderr", "ldst_parameter_catalog"}}
            for row in rows]


def usable_evolution_parent(rows, champion_rows):
    """Require paired, verified training evidence before opting out of fallback."""
    if not isinstance(rows, list) or not rows or len(rows) != len(champion_rows):
        return False
    feasible_statuses = {"optimal", "timelimit", "nodelimit", "totalnodelimit", "stallnodelimit",
                         "gaplimit", "sollimit", "bestsollimit", "memlimit", "restartlimit",
                         "userinterrupt", "terminate"}
    for before, after in zip(champion_rows, rows):
        if not isinstance(after, dict) or any(key not in after for key in ("instance_id", "seed")):
            return False
        if (after["instance_id"], after["seed"]) != (before.get("instance_id"), before.get("seed")):
            return False
        if after.get("error") or after.get("verification_errors"):
            return False
        stats = after.get("policy_stats")
        if isinstance(stats, dict) and stats.get("score_failures", 0):
            return False
        if after.get("status") == "infeasible" or before.get("status") == "infeasible":
            # Preserve the existing paired-infeasible baseline semantics. This
            # does not certify infeasibility; all outer release gates still apply.
            if after.get("status") != "infeasible" or before.get("status") != "infeasible":
                return False
        elif after.get("status") not in feasible_statuses or after.get("feasible") is not True:
            return False
    return True


def resolve_candidate_parent(node, champion, champion_name, champion_train, prepared, failed_nodes):
    """Resolve dependency failures before reading or inheriting any candidate code."""
    failed = sorted(dep for dep in node["depends_on"] if dep in failed_nodes)
    can_fallback = (node.get("role") in {"tuning", "heuristic"}
                    and node.get("upstream_failure_policy", "skip") == "champion")
    reason = None
    if failed:
        reason = "Required upstream agent failed or rejected its proposal"
    elif node["base_from"] == "champion":
        return {"parent": champion, "measurements": champion_train}
    elif node["base_from"] in prepared:
        base = prepared[node["base_from"]]
        if can_fallback and not usable_evolution_parent(base.get("train_rows"), champion_train):
            reason = "Upstream candidate lacks paired verified training measurements"
        elif any(row.get("error") or row.get("verification_errors") for row in base["train_rows"]):
            reason = "Upstream candidate failed original-model validation"
        else:
            return {"parent": base["candidate"], "measurements": base["train_rows"]}
    else:
        reason = "Upstream candidate unavailable"
    if can_fallback:
        # This is the independently validated champion at this round's start;
        # never use a failed proposal as either the source or its metric baseline.
        fallback = {"policy": "champion", "reason": reason, "failed_dependencies": failed,
                    "requested_base": node["base_from"], "selected_base": champion_name}
        return {"parent": champion, "measurements": champion_train, "upstream_fallback": fallback}
    return {"error": reason}


def feedback_history(history, max_records=60, max_bytes=60000):
    """Bound recent feedback without sending proposed code or huge error logs.

    Complete history stays on disk. Each round consumes one immutable snapshot,
    so parallel agents see the same completed prior experiments.
    """
    def clip(value, max_text=2000, max_items=20):
        if isinstance(value, str):
            return value[:max_text] + (" [truncated]" if len(value) > max_text else "")
        if isinstance(value, list):
            return [clip(item, max_text, max_items) for item in value[:max_items]]
        if isinstance(value, dict):
            return {key: clip(item, max_text, max_items) for key, item in value.items()}
        return value

    def core(row):
        # Long assumption/risk lists can exceed the entire budget even after
        # per-string clipping. Retain the newest outcome rather than dropping all
        # feedback, and leave room for older small records.
        keys = ("name", "node_id", "round_id", "status", "stage", "selected", "approve",
                "proposal_summary", "summary", "error", "reason", "review", "review_approve")
        compact = {key: clip(row[key], 500, 3) for key in keys if key in row}
        for name in ("train", "validation"):
            if isinstance(row.get(name), dict):
                compact[name] = {key: clip(row[name][key], 300, 3)
                                 for key in ("eligible", "speedup", "reasons") if key in row[name]}
        compact["feedback_truncated"] = True
        return compact

    if max_records <= 0 or max_bytes < 2:
        return []
    selected, size = [], 2
    for row in reversed(history[-max_records:]):
        record = clip(row)
        length = len(json.dumps(record, ensure_ascii=False).encode("utf-8")) + 2
        if size + length > max_bytes:
            record = core(row)
            length = len(json.dumps(record, ensure_ascii=False).encode("utf-8")) + 2
        if size + length > max_bytes:
            continue
        selected.append(record)
        size += length
    return list(reversed(selected))


def reporter_feedback(history, reviews, finalist, upstream, verifier_id):
    """Prepare bounded report-only evidence while full artifacts remain on disk.

    This helper is used only after the finalist's holdout evaluation. It never
    changes the feedback routed to diagnostic/proposer/verifier agents.
    """
    bounded_history = feedback_history(history)
    review_rows = [{"name": name, **{key: review[key] for key in
                   ("summary", "approve", "assumptions", "risks") if key in review}}
                   for name, review in reviews.items() if name != finalist]
    if finalist in reviews:
        # feedback_history prioritizes its last item, including when the chosen
        # finalist was reviewed many rounds before the latest experiment.
        selected = reviews[finalist]
        review_rows.append({"name": finalist, **{key: selected[key] for key in
                           ("summary", "approve", "assumptions", "risks") if key in selected}})
    compact_review_rows = feedback_history(review_rows, max_records=10, max_bytes=18000)
    compact_reviews = {row["name"]: {key: value for key, value in row.items() if key != "name"}
                       for row in compact_review_rows}
    review_packet = {"reviews": compact_reviews, "selected_finalist": finalist,
                     "selected_finalist_review_available": finalist in reviews,
                     "reviews_total": len(reviews), "reviews_prepared": len(compact_reviews),
                     "summaries_only": True}
    bounded_upstream = {}
    if verifier_id in upstream:
        bounded_upstream[verifier_id] = review_packet
    for node_id, response in upstream.items():
        if node_id == verifier_id:
            continue
        # A reporter can depend directly on a proposer. Never reintroduce its
        # complete generated source files through that alternate context path.
        row = {"name": node_id, **{key: response[key] for key in
               ("summary", "approve", "assumptions", "risks") if key in response},
               "changed_files": [item["path"] for item in response.get("files", [])]}
        compact = feedback_history([row], max_records=1, max_bytes=3000)
        if not compact:
            continue
        candidate = {**bounded_upstream, node_id: compact[0]}
        if len(json.dumps(candidate, ensure_ascii=False).encode("utf-8")) <= 30000:
            bounded_upstream = candidate
    counts = {"history_records_total": len(history), "history_records_prepared": len(bounded_history),
              "history_compacted": bounded_history != history,
              "reviews_total": len(reviews), "reviews_prepared": len(compact_reviews),
              "upstream_nodes_total": len(upstream), "upstream_nodes_prepared": len(bounded_upstream),
              "summaries_only": True}
    return bounded_history, bounded_upstream, counts


def load_project(project):
    sources(project)
    schema = read_json(Path(project) / "domain.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    instances = read_json(Path(project) / "instances.json")
    seen_ids, seen_params = set(), set()
    if set(instances) != {"train", "validation", "test"}:
        raise ValueError("instances.json must define train, validation and test")
    for split, rows in instances.items():
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Empty split: {split}")
        for row in rows:
            if set(row) != {"id", "params"} or not isinstance(row["id"], str):
                raise ValueError("Each instance must contain string id and params")
            key = json.dumps(row["params"], sort_keys=True, allow_nan=False)
            if row["id"] in seen_ids or key in seen_params:
                raise ValueError("Duplicate IDs/parameters across benchmark instances")
            seen_ids.add(row["id"])
            seen_params.add(key)
            validator.validate(row["params"])
    from .dataset_split import validate_protocol
    validate_protocol(project,instances)
    return instances


class DemoBackend:
    """Deterministic fixture; never presented as a real LLM run."""
    def __init__(self, project):
        self.project = Path(project)

    def call(self, role, context, workdir):
        files = []
        if role == "formulation":
            fixture = self.project / "demo_candidate" / "model.py"
            if not fixture.exists():
                fixture = self.project / "demo_candidate.py"
            files = [{"path": "model.py", "content": fixture.read_text(encoding="utf-8")}]
        elif role == "tuning":
            files = [{"path": "settings.json", "content": '{"heuristics/rins/freq": 10}'}]
        return {"summary": f"Offline fixture for {role}; no LLM was called.", "files": files,
                "assumptions": ["Facility demo domain"], "risks": ["Empirical validation only"],
                "approve": True}


def optimize(project, config, output_root, backend=None, demo=False, team=None):
    from .agents import ClaudeBackend, find_claude
    from .exporter import export_bundle
    from .runner import run_instance
    from .team import default_team, validate_team, prepare_context, proposal_layers, effective_model

    team = validate_team(team or default_team())
    if team.get('workflow') == 'exact_recipes_v1':
        if demo:
            raise ValueError('Recipe reproduction requires real agents or an explicit test backend')
        from .recipe_workflow import optimize_recipes
        return optimize_recipes(project, config, output_root, team, backend=backend)
    active = [n for n in team["nodes"] if n["enabled"]]
    for node in active:
        effective_model(node, config["claude"])
    diagnostic_node = next(n for n in active if n["role"] == "diagnostic")
    verifier_node = next(n for n in active if n["role"] == "verifier")
    reporter_node = next((n for n in active if n["role"] == "reporter"), None)
    actual_claude = backend is None and not demo
    project = Path(project).resolve()
    instances = load_project(project)
    from .dataset_split import validate_protocol, training_feedback
    split_protocol = validate_protocol(project,instances)
    if backend is None and not demo:
        if not find_claude(config["claude"].get("executable")):
            raise RuntimeError("Claude Code missing: install it or set CLAUDE_EXECUTABLE")
        if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
            raise RuntimeError("Set gateway credentials locally (ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN); use demo without credentials")
    backend = backend or (DemoBackend(project) if demo else ClaudeBackend(config["claude"]))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = Path(output_root).resolve() / f"{stamp}-{uuid.uuid4().hex[:8]}"
    run.mkdir(parents=True)
    reference = copy_candidate(project, run / "reference")
    reference_hash = fingerprint(reference)
    from importlib.metadata import version
    from pyscipopt import Model
    probe = Model()
    solver_versions = {"pyscipopt": version("pyscipopt"),
                       "scip": f"{probe.getMajorVersion()}.{probe.getMinorVersion()}.{probe.getTechVersion()}"}
    probe.freeProb()
    write_json(run / "config.json", config)
    write_json(run / "team.json", team)
    write_json(run / "instances.json", instances)
    if split_protocol:
        write_json(run / "split_protocol.json",split_protocol)
    write_json(run / "environment.json", {"python": sys.version, "platform": platform.platform(), **solver_versions,
               "backend": "demo_fixture" if demo else "claude_code", "reference_sha256": reference_hash})
    events = []
    event_lock = threading.Lock()

    def event(kind, **payload):
        record = {"kind": kind, "timestamp": datetime.now(timezone.utc).isoformat(), **payload}
        with event_lock:
            events.append(record)
            with (run / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
            print(f"[{kind}] {payload.get('name', payload.get('message', ''))}", flush=True)

    def benchmark(candidate, split, label):
        results = []
        total = len(instances[split]) * len(config["seeds"])
        for instance in instances[split]:
            for seed in config["seeds"]:
                if label == "baseline":
                    step = len(results) + 1
                    detail = f"{split} {step}/{total} · {instance['id']} · seed={seed}"
                    event("baseline_solve", split=split, step=step, total=total, stage="start",
                          message=f"{detail} · 求解中（SCIP 时限 {config['time_limit']} 秒）")
                row = run_instance(candidate, reference, instance["params"], time_limit=config["time_limit"],
                                   gap_limit=config["gap_limit"], seed=seed,
                                   log_path=run / "measurements" / f"{label}-{split}-{len(results)}.scip.log")
                row.update(instance_id=instance["id"], seed=seed)
                results.append(row)
                if label == "baseline":
                    event("baseline_solve", split=split, step=step, total=total, stage="finish",
                          status=row["status"], message=f"{detail} · {row['status']}")
                if fingerprint(reference) != reference_hash:
                    raise RuntimeError("Reference files changed during candidate execution")
        write_json(run / "measurements" / f"{label}-{split}.json", results)
        return results

    def ask(node, context, name, upstream=None):
        workdir = run / "workspaces" / node["workspace"] / name
        workdir.mkdir(parents=True)
        model_id = effective_model(node, config["claude"])
        if split_protocol and node['role']!='reporter':
            context = training_feedback(context)
        context = prepare_context({**node, "model": model_id}, context, upstream)
        write_json(workdir / "context.json", context)
        write_json(workdir / "invocation.json", {"node_id": node["id"], "role": node["role"],
                   "model": model_id, "skills": node.get("skills", []),
                   "tuning_mode": node.get("tuning_mode", "parameters"),
                   "backend": "demo_fixture" if demo else "claude_code" if actual_claude else "custom"})
        (workdir / "system_prompt.txt").write_text(
            ClaudeBackend._system_prompt(node["role"], node["prompt"], node.get("skills", []),
                                        node.get("tuning_mode", "parameters")), encoding="utf-8")
        event("agent_started", name=name, node_id=node["id"], role=node["role"], model=model_id, workspace=str(workdir))
        caller = ClaudeBackend({**config["claude"], "prompt_override": node["prompt"], "model": model_id,
                                "skills": node.get("skills", []),
                                "tuning_mode": node.get("tuning_mode", "parameters")}) if actual_claude else backend
        try:
            result = caller.call(node["role"], context, workdir)
        except Exception as exc:
            event("agent_failed", name=name, node_id=node["id"], message=str(exc))
            raise
        write_json(workdir / "response.json", result)
        event("agent_completed", name=name, node_id=node["id"], role=node["role"])
        return result

    progress = {"rounds_requested": config["rounds"], "rounds_completed": 0,
                "stop_reason": "running", "rounds": []}
    write_json(run / "rounds.json", progress)
    event("baseline", name="train + validation (real SCIP)")
    try:
        base_train = benchmark(reference, "train", "baseline")
        base_validation = benchmark(reference, "validation", "baseline")
        for row in base_train + base_validation:
            if row.get("error") or row.get("verification_errors"):
                raise RuntimeError(f"Invalid baseline; inspect {run / 'measurements'}")
    except Exception:
        progress["stop_reason"] = "baseline_failed"
        write_json(run / "rounds.json", progress)
        raise
    champion, champion_name = reference, "baseline"
    champion_train, champion_validation = base_train, base_validation
    history = []
    last_formulation_trial = {}
    review_responses = {}
    stale_rounds = 0
    diagnostic = None

    def remember(record):
        history.append(record)
        write_json(run / "history.json", history)

    def proposal_notes(proposal):
        return {"proposal_summary": proposal["summary"], "assumptions": proposal["assumptions"],
                "risks": proposal["risks"], "changed_files": [item["path"] for item in proposal["files"]]}

    def finish_round(summary, state="completed", error=None):
        records = history[summary["history_start"]:]
        summary.update(state=state, champion_after=champion_name,
                       improved=champion_name != summary["champion_before"],
                       validation_speedup_after=compare(base_validation, champion_validation, config)["speedup"],
                       evaluated=sum(row["status"] == "evaluated" for row in records),
                       no_change=sum(row["status"] == "no_change" for row in records),
                       rejected=sum(row["status"] == "proposal_rejected" or
                                    (row["status"] == "evaluated" and (not row["train"]["eligible"] or
                                     ("validation" in row and not row["validation"]["eligible"]))) for row in records),
                       failed=sum(row["status"] in {"candidate_failed", "diagnostic_failed"} for row in records),
                       skipped=sum(row["status"] == "dependency_skipped" for row in records),
                       fallbacks=sum(bool(row.get("upstream_fallback")) for row in records),
                       history_end=len(history), no_improvement_rounds=stale_rounds)
        if error is not None:
            summary["error"] = error
        progress["rounds_completed"] = sum(row["state"] == "completed" for row in progress["rounds"])
        write_json(run / "rounds.json", progress)
        event("round_completed" if state == "completed" else "round_failed", name=str(summary["round_id"]), **summary)

    from .seed_candidate import load_seed, describe_seed
    seed, seed_consumed = None, False
    if not demo and any(n["role"] == "formulation" for n in active):
        try:
            seed = load_seed(project, reference_hash)
        except (OSError, ValueError, RecursionError) as exc:
            event("seed_skipped", name="seed_candidate", message=str(exc))
        if seed:
            write_json(run / "seed_manifest.json", seed[0])
    for round_id in range(1, config["rounds"] + 1):
        current_gate = compare(base_validation, champion_validation, config)
        current_score = current_gate["selection_score"]
        round_summary = {"round_id": round_id, "state": "running", "champion_before": champion_name,
                         "champion_after": champion_name, "improved": False,
                         "validation_speedup_before": current_gate["speedup"], "validation_speedup_after": current_gate["speedup"],
                         "evaluated": 0, "no_change": 0, "rejected": 0, "failed": 0, "skipped": 0,
                         "fallbacks": 0,
                         "history_start": len(history), "history_end": len(history),
                         "no_improvement_rounds": stale_rounds}
        progress["rounds"].append(round_summary)
        write_json(run / "rounds.json", progress)
        event("round", name=str(round_id), round_id=round_id, max_rounds=config["rounds"])
        event("round_started", name=str(round_id), **round_summary)
        prior_history = feedback_history(history)
        loop_state = {"round_id": round_id, "max_rounds": config["rounds"], "champion": champion_name,
                      "champion_validation_speedup": current_gate["speedup"], "no_improvement_rounds": stale_rounds,
                      "history_records_total": len(history), "history_records_supplied": len(prior_history)}
        diagnostic_context = {"sources": sources(champion), "original_sources": sources(reference),
                              "instances": instances["train"], "measurements": agent_metrics(champion_train),
                              "reference_measurements": agent_metrics(base_train), "history": prior_history,
                              "objective": config, "solver_versions": solver_versions, "loop_state": loop_state}
        if diagnostic is not None:
            diagnostic_context["diagnostic"] = diagnostic
        try:
            diagnostic = ask(diagnostic_node, diagnostic_context, f"r{round_id}-diagnostic")
        except Exception as exc:
            remember({"name": f"r{round_id}-diagnostic", "node_id": diagnostic_node["id"], "round_id": round_id,
                      "status": "diagnostic_failed", "error": str(exc)})
            progress["stop_reason"] = "diagnostic_failed"
            finish_round(round_summary, "failed", str(exc))
            raise
        common_context = {"sources": sources(champion), "original_sources": sources(reference),
                   "instances": instances["train"], "measurements": agent_metrics(champion_train),
                   "diagnostic": diagnostic, "history": prior_history, "loop_state": loop_state,
                   "objective": config, "solver_versions": solver_versions,
                   "contract": "model.py build_model(params)->Model; mapping.py map_solution(params,values)->original values; solver.py configure(model,params); settings.json flat SCIP parameters. Domain cannot change. Preserve objective sense and value."}
        prepared = {}
        responses = {diagnostic_node["id"]: diagnostic}
        failed_nodes = set()
        # Dependency layers drive actual execution. A node can inherit an upstream candidate.
        for layer in proposal_layers(team):
            with ThreadPoolExecutor(max_workers=config["parallel_agents"]) as pool:
                pending = []
                for node in layer:
                    name = f"r{round_id}-{node['id']}"
                    selection = resolve_candidate_parent(node, champion, champion_name, champion_train,
                                                         prepared, failed_nodes)
                    if "error" in selection:
                        failed_nodes.add(node["id"])
                        remember({"name": name, "node_id": node["id"], "round_id": round_id,
                                  "status": "dependency_skipped", "error": selection["error"]})
                        event("dependency_skipped", name=name, node_id=node["id"], message=selection["error"])
                        continue
                    parent, parent_measurements = selection["parent"], selection["measurements"]
                    fallback = selection.get("upstream_fallback")
                    context = {**common_context, "sources": sources(parent), "measurements": agent_metrics(parent_measurements)}
                    if node["role"] == "formulation" and "reference_measurements" in node["context"]:
                        context["reference_measurements"] = agent_metrics(base_train)
                        from .mapping_repair import training_mapping_contract
                        context['diagnostic'] = {**diagnostic, 'mapping_contract':training_mapping_contract(base_train)}
                    if (node["id"] in last_formulation_trial and
                            {"history", "measurements"} <= set(node["context"])):
                        # A rejected candidate is no longer the parent. Keep its measured
                        # bottleneck visible to this node without exposing holdout rows.
                        trial, observed = last_formulation_trial[node["id"]]
                        context["history"] = feedback_history([
                            {**h, "training_observations": observed} if h.get("name") == trial else h
                            for h in prior_history])
                    if fallback:
                        fallback["parent_sha256"] = fingerprint(parent)
                        context["upstream_fallback"] = fallback
                        event("upstream_fallback", name=name, node_id=node["id"], round_id=round_id,
                              message=f"{fallback['reason']}; continuing from champion {champion_name}",
                              **fallback)
                    upstream = {dep: responses[dep] for dep in node["depends_on"] if dep in responses
                                and dep not in failed_nodes and (not fallback or dep == diagnostic_node["id"])}
                    use_seed = (seed is not None and not seed_consumed and round_id == 1
                                and node["role"] == "formulation" and {"model.py","mapping.py"} <= set(node["source_files"])
                                and "sources" in node["context"] and fingerprint(parent) == reference_hash)
                    if use_seed:
                        seed_consumed = True
                        event("local_seed", name=name, node_id=node["id"], round_id=1,
                              message="Testing pinned local formulation seed; generator call omitted",
                              candidate_sha256=seed[0]["candidate_sha256"])
                    future = None if use_seed or node.get("tuning_mode") in {"milp_evo", "ldst"} else pool.submit(ask, node, context, name, upstream)
                    pending.append((node, parent, parent_measurements, future, context, upstream, fallback, use_seed))
                for node, parent, parent_measurements, future, node_context, node_upstream, fallback, use_seed in pending:
                    name = f"r{round_id}-{node['id']}"
                    provenance = {"upstream_fallback": fallback} if fallback else {}
                    try:
                        if use_seed:
                            provenance["proposal_source"] = "local_seed"
                            proposal = seed[1]
                        elif node.get("tuning_mode") == "ldst":
                            from .ldst import tune_solver
                            proposal = tune_solver(
                                node=node, context=prepare_context(node, node_context, node_upstream), parent=parent,
                                workdir=run / "ldst" / name,
                                ask=lambda payload, call_name: ask(node, payload, call_name),
                                benchmark=lambda candidate, label: benchmark(candidate, "train", label),
                                emit=event, config=node["ldst"])
                        elif node.get("tuning_mode") == "milp_evo":
                            from .evolution import evolve_solver
                            # Solver evaluations stay serial. The inner population sees
                            # only this node's selected context and training instances.
                            evo_context = prepare_context(node, node_context, node_upstream)
                            write_json(run / "evolution" / name / "parent_selection.json", {
                                "requested_base": node["base_from"], "parent": str(parent),
                                "parent_sha256": fingerprint(parent), **provenance})
                            proposal = evolve_solver(
                                node=node, context=evo_context, parent=parent,
                                workdir=run / "evolution" / name,
                                ask=lambda payload, call_name, phase: ask(node, {**payload, **provenance}, call_name),
                                benchmark=lambda candidate, label: benchmark(candidate, "train", label),
                                emit=event, config=node["evolution"])
                        else:
                            proposal = future.result()
                        responses[node["id"]] = describe_seed(proposal) if use_seed else proposal
                        record = {"name": name, "node_id": node["id"], "round_id": round_id,
                                  "parent": str(parent), **provenance, **proposal_notes(proposal)}
                        if not proposal["approve"]:
                            failed_nodes.add(node["id"])
                            remember({**record, "status": "proposal_rejected"})
                            event("proposal_rejected", name=name, node_id=node["id"], round_id=round_id)
                            continue
                        candidate = apply_proposal(parent, run / "candidates" / name, node["role"], proposal,
                                                   tuning_mode=node.get("tuning_mode", "parameters")) if proposal["files"] else parent
                        if not proposal["files"] or fingerprint(candidate) == fingerprint(parent):
                            # A successful no-op still supplies the exact inherited
                            # code and paired measurements to dependent agents.
                            prepared[node["id"]] = {"node": node, "candidate": parent, "proposal": proposal,
                                "name": name, "parent": str(parent), "train_rows": parent_measurements, "changed": False,
                                **provenance}
                            remember({**record, "status": "no_change", "reason": "No source changes relative to inherited parent"})
                            event("no_change", name=name, node_id=node["id"], round_id=round_id)
                            continue
                        train_rows = benchmark(candidate, "train", name)
                        if (node["role"] == "formulation" and
                                any(f["path"] == "mapping.py" for f in proposal["files"]) and
                                any(r.get("verification_errors") for r in train_rows)):
                            from .mapping_repair import repair_index_split
                            try:
                                fix = repair_index_split(sources(candidate)["mapping.py"], train_rows)
                            except (ValueError, RecursionError, SyntaxError):
                                fix = None
                            if fix is not None:
                                fixed_source, prefix = fix
                                # A dot cannot occur in a user-defined node ID.
                                repair_name = name + ".mapping-repair"
                                fixed_file = {"path": "mapping.py", "content": fixed_source}
                                fixed = apply_proposal(candidate, run / "candidates" / repair_name,
                                                       "formulation", {"files": [fixed_file]})
                                fixed_rows = benchmark(fixed, "train", repair_name)
                                adopted = usable_evolution_parent(fixed_rows, base_train)
                                evidence = {"method": "indexed_prefix_rsplit", "prefix": prefix,
                                            "original": name, "attempt": repair_name, "split": "train",
                                            "passed_training_checks": adopted}
                                provenance["mapping_repair"] = evidence
                                event("mapping_repair", name=repair_name, node_id=node["id"],
                                      round_id=round_id, **evidence)
                                if adopted:
                                    # Keep the failed proposal, source and training rows under the
                                    # original name. The reviewer and all descendants see the fix.
                                    files = [fixed_file if item["path"] == "mapping.py" else item
                                             for item in proposal["files"]]
                                    proposal = {**proposal, "files": files, "summary": proposal["summary"] +
                                                " [Locally repaired indexed-prefix parsing in mapping.py.]"}
                                    responses[node["id"]] = proposal
                                    candidate, train_rows, name = fixed, fixed_rows, repair_name
                        def review_candidate(path,label,rows,patch_proposal):
                            packet = {**proposal, 'summary':proposal['summary']+' '+patch_proposal.get('summary','')}
                            verdict = ask(verifier_node, {"original_sources":sources(reference), "candidate_sources":sources(path),
                                "proposal":packet, "measurements":agent_metrics(rows), "reference_measurements":agent_metrics(base_train),
                                "instances":instances['train'], "history":prior_history, "loop_state":loop_state}, f'{label}-verifier')
                            review_responses[label] = verdict
                            return verdict
                        initial_review = review_candidate(candidate,name,train_rows,{}) if usable_evolution_parent(train_rows,base_train) else None
                        mapping_failed = any(r.get('verification_errors') for r in train_rows) and any(r.get('solution') for r in train_rows)
                        if (node['role'] == 'formulation' and config['mapping_repair_attempts'] and
                                (mapping_failed or (initial_review and not initial_review['approve']))):
                            from .mapping_repair import repair_with_agent
                            repair_node = {**node, 'prompt':
                                'Repair only mapping.py using the supplied original validation failures. '
                                'The formulation and evaluation policy are frozen. Return only mapping.py '
                                'or a no-change rejection. Restore each removed max-outflow auxiliary as '
                                'max of actual candidate outgoing flows, for GPUs AND copying switches. '
                                'Never clamp this value by guessed incoming sums. Use original topology '
                                'semantics to identify switches; do not infer them from incumbent values. '
                                'Preserve all existing original variables and cover absent-flow zeros. '
                                'Address diagnostic.independent_review counterexamples as well as execution errors. '
                                'Sibling model imports are supported at mapping module scope; import metadata helpers there. '
                                'Reuse an existing describe(params) helper for switch_indices when available; '
                                'presence of buffer variables does not identify switch nodes. '
                                'Explain why the repair meets the original variable and constraint contract.'}
                            repair_context = {**node_context, 'measurements':agent_metrics(train_rows),
                                              'diagnostic':{**node_context.get('diagnostic',{}),'independent_review':initial_review}}
                            repair_trace = []
                            def record_repair(detail):
                                repair_trace.append(detail)
                                event('mapping_repair_attempt',name=name,node_id=node['id'],round_id=round_id,
                                      message=f"Repair {detail['repair_attempt']}: " + ('accepted after checks and review' if detail.get('accepted') else 'rejected; feedback retained'),**detail)
                            fix = repair_with_agent(candidate,name,repair_context,
                                lambda payload,label: ask(repair_node,payload,label),
                                lambda path,label: benchmark(path,'train',label),base_train,
                                attempts=config['mapping_repair_attempts'],
                                on_attempt=record_repair, review=review_candidate)
                            evidence = {'method':'bounded_mapping_only_agent','original':name,
                                        'split':'train','passed_training_checks':fix is not None,'attempts':repair_trace}
                            event('mapping_agent_repair',name=name,node_id=node['id'],round_id=round_id,**evidence)
                            provenance['mapping_agent_repair'] = evidence
                            if fix is not None:
                                candidate,train_rows,repair_proposal = fix
                                original_files = [f for f in proposal['files'] if f['path'] != 'mapping.py']
                                proposal = {**proposal, 'files':original_files+repair_proposal['files'],
                                            'summary':proposal['summary']+' Mapping repaired: '+repair_proposal['summary']}
                                name = candidate.name
                                responses[node['id']] = proposal
                        if use_seed:
                            proposal = describe_seed(proposal)
                            responses[node["id"]] = proposal
                        if name in review_responses and not review_responses[name]['approve']:
                            failed_nodes.add(node['id'])
                        prepared[node["id"]] = {"node": node, "candidate": candidate, "proposal": proposal,
                                                  "name": name, "parent": str(parent), "train_rows": train_rows, "changed": True,
                                                  **provenance}
                        if any(row.get("error") or row.get("verification_errors") for row in train_rows):
                            failed_nodes.add(node["id"])
                    except Exception as exc:
                        failed_nodes.add(node["id"])
                        remember({"name": name, "node_id": node["id"], "round_id": round_id,
                                  "status": "candidate_failed", "stage": "proposal_or_training", "error": str(exc),
                                  **provenance})
                        event("candidate_failed", name=name, node_id=node["id"], message=str(exc))
        options = []
        # Benchmark remains serial, independent of agent concurrency and canvas layout.
        for prepared_candidate in prepared.values():
            if not prepared_candidate["changed"]:
                continue
            node = prepared_candidate["node"]
            proposal, candidate, name = (prepared_candidate[key] for key in ("proposal", "candidate", "name"))
            provenance = {"upstream_fallback": prepared_candidate["upstream_fallback"]} if prepared_candidate.get("upstream_fallback") else {}
            if "mapping_repair" in prepared_candidate:
                provenance["mapping_repair"] = prepared_candidate["mapping_repair"]
            if "mapping_agent_repair" in prepared_candidate:
                provenance["mapping_agent_repair"] = prepared_candidate["mapping_agent_repair"]
            if "proposal_source" in prepared_candidate:
                provenance["proposal_source"] = prepared_candidate["proposal_source"]
            try:
                rows = prepared_candidate["train_rows"]
                if node["role"] == "formulation":
                    keys = ("instance_id", "seed", "status", "feasible", "gap", "n_vars", "n_cons",
                            "n_nodes", "primal_bound", "dual_bound", "wall_time", "process_wall_time",
                            "phase_times")
                    last_formulation_trial[node["id"]] = (name, [
                        {k: row[k] for k in keys if k in row} for row in rows])
                # Correctness issues are included for an independent reviewer; performance gate is deterministic.
                review = review_responses.get(name) or ask(verifier_node, {"original_sources": sources(reference), "candidate_sources": sources(candidate),
                             "proposal": proposal, "measurements": agent_metrics(rows), "reference_measurements": agent_metrics(base_train),
                             "instances": instances["train"], "history": prior_history, "loop_state": loop_state}, f"{name}-verifier",
                             {dep: responses[dep] for dep in verifier_node["depends_on"] if dep in responses})
                review_responses[name] = review
                gate = compare(base_train, rows, config)
                if not review["approve"]:
                    gate["eligible"] = False
                    gate["reasons"].append("Independent verifier agent rejected candidate")
                record = {"name": name, "node_id": node["id"], "parent": prepared_candidate["parent"],
                          "round_id": round_id, "status": "evaluated", "selected": False,
                          **provenance,
                          "train": gate, "review": review["summary"], "review_approve": review["approve"],
                          "measurement_errors": [{key: row[key] for key in
                              ("instance_id", "seed", "error", "verification_errors") if key in row}
                              for row in rows if row.get("error") or row.get("verification_errors")], **proposal_notes(proposal)}
                if gate["eligible"]:
                    validation = benchmark(candidate, "validation", name)
                    validation_gate = compare(base_validation, validation, config)
                    record["validation"] = validation_gate
                    if validation_gate["eligible"]:
                        options.append((validation_gate["selection_score"], name, candidate, rows, validation))
                remember(record)
                event("candidate", name=name, node_id=node["id"], result=record)
            except Exception as exc:
                remember({"name": name, "node_id": node["id"], "round_id": round_id,
                          "status": "candidate_failed", "stage": "review_or_validation", "error": str(exc), **provenance})
                event("candidate_failed", name=name, message=str(exc))
        if options:
            score, name, candidate, rows, validation = max(options, key=lambda option: option[0])
            if score > current_score:
                champion, champion_name = candidate, name
                champion_train, champion_validation = rows, validation
                next(row for row in reversed(history) if row["name"] == name)["selected"] = True
                write_json(run / "history.json", history)
                event("champion", name=name, validation_selection_score=score,
                      validation_speedup=compare(base_validation, validation, config)["speedup"])
        stale_rounds = 0 if champion_name != round_summary["champion_before"] else stale_rounds + 1
        finish_round(round_summary)
        patience = config.get("no_improvement_patience", 0)
        if patience and stale_rounds >= patience and round_id < config["rounds"]:
            progress["stop_reason"] = "no_improvement"
            event("early_stopped", name=str(round_id), reason="no_improvement", no_improvement_rounds=stale_rounds)
            break

    if progress["stop_reason"] == "running":
        progress["stop_reason"] = "completed_rounds"
    write_json(run / "rounds.json", progress)

    # Freeze selection before touching test data. A failed test cannot trigger another search on that test set.
    selection_before_holdout = champion_name
    event("holdout", name=champion_name)
    base_test = benchmark(reference, "test", "baseline")
    if any(row.get("error") or row.get("verification_errors") for row in base_test):
        raise RuntimeError("Reference failed final holdout; release blocked")
    if champion_name == "baseline":
        final_gate = {"eligible": False, "speedup": None, "reasons": ["No candidate passed selection"]}
    else:
        candidate_test = benchmark(champion, "test", champion_name)
        final_gate = compare(base_test, candidate_test, config)
    if not final_gate["eligible"]:
        champion, champion_name = reference, "baseline"
    release = {"selected": champion_name, "improved": final_gate["eligible"], "holdout": final_gate,
               "assurance": "empirical_only_not_formal_equivalence", "backend": "demo_fixture" if demo else "claude_code",
               "candidate_sha256": fingerprint(champion), "reference_sha256": reference_hash,
               "config": config, "team_name": team["name"], "selection_before_holdout": selection_before_holdout,
               **progress, "test_reuse": "Do not repeatedly tune against this holdout across runs"}
    if split_protocol:
        release['dataset_split'] = split_protocol
    # Informational reporter has no ability to alter release gates/files.
    if reporter_node:
        try:
            history_view, upstream_view, counts = reporter_feedback(
                history, review_responses, selection_before_holdout,
                {dep: responses.get(dep, {}) for dep in reporter_node["depends_on"]
                 if dep in responses or dep == verifier_node["id"]}, verifier_node["id"])
            release["reporter_feedback"] = counts
            release["agent_report"] = ask(reporter_node, {"release": release, "history": history_view}, "reporter",
                                           upstream_view)["summary"]
        except Exception as exc:
            release["reporter_error"] = str(exc)
    write_json(run / "release.json", release)
    export_bundle(champion, reference, run / "bundle", release)
    speed_text = "not measured" if final_gate["speedup"] is None else f"{final_gate['speedup']:.3f}x"
    summary = (f"# MILP specialization run\n\nBackend: {release['backend']}\n\n"
               f"Selected: {champion_name}\n\nImproved on held-out tests: {release['improved']}\n\n"
               f"Finalist evaluated on holdout: {selection_before_holdout}\n\n"
               f"Rounds completed: {progress['rounds_completed']}/{progress['rounds_requested']}; stop reason: {progress['stop_reason']}\n\n"
               f"Holdout speedup: {speed_text}\n\n"
               "Assurance: finite empirical checks + agent review; not a proof of equivalence over the parameter domain.\n\n"
               "Production entrypoint: `bundle/solve.py`. No Claude Code or API key required.\n\n"
               f"Gate details: {json.dumps(final_gate, ensure_ascii=False)}\n\n"
               "| Round | Champion after round | Improved | Evaluated | No change | Rejected | Failed | Skipped |\n"
               "| --- | --- | --- | --- | --- | --- | --- | --- |\n" +
               "".join(f"| {row['round_id']} | {row['champion_after']} | {row['improved']} | {row['evaluated']} | "
                       f"{row['no_change']} | {row['rejected']} | {row['failed']} | {row['skipped']} |\n"
                       for row in progress["rounds"]))
    (run / "report.md").write_text(summary, encoding="utf-8")
    event("complete", name=str(run))
    return run
