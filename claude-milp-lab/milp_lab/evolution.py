"""Bounded, measured evolution of joint SCIP cut/branch scoring policies.

This is an adaptation of MILP-Evo: archive coordinates are deterministic source
descriptors, not LLM diversity ratings. Only the supplied train benchmark is
called. The outer controller remains responsible for validation and holdout.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
from pathlib import Path

from .agents import redact, validate_result
from .solver_policy import DEFAULT_POLICY, POLICY_CONTRACT, compile_policy
from .storage import copy_candidate, fingerprint, write_json


DEFAULTS = {"generations": 2, "population_size": 2, "islands": 2, "repair_attempts": 1}
STAT_KEYS = ("cut_calls", "cut_success", "cut_fallback", "branch_calls", "branch_success", "branch_fallback", "score_failures")


def validate_config(supplied=None):
    supplied = {} if supplied is None else supplied
    if not isinstance(supplied, dict) or set(supplied) - set(DEFAULTS):
        raise ValueError("Unknown evolution configuration fields")
    config = {**DEFAULTS, **supplied}
    for name, low, high in (("generations", 1, 5), ("population_size", 2, 6),
                            ("islands", 1, config["population_size"]), ("repair_attempts", 0, 1)):
        if type(config[name]) is not int or not low <= config[name] <= high:
            raise ValueError(f"evolution {name} must be {low}..{high}")
    return config


def _brief(value, limit=1800):
    return redact(str(value))[:limit]


def _descriptor(source):
    tree = ast.parse(source)
    canonical = ast.dump(tree, annotate_fields=True, include_attributes=False)
    axes = []
    for name in ("cut_score", "branch_score"):
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
        size = sum(isinstance(node, (ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare,
                                     ast.IfExp, ast.Call, ast.Subscript)) for node in ast.walk(function))
        features = len({node.value for node in ast.walk(function)
                        if isinstance(node, ast.Constant) and isinstance(node.value, str)})
        axes.append(min(3, (size + features) // 3))
    return hashlib.sha256(canonical.encode()).hexdigest(), ":".join(map(str, axes))


def _train_rows(rows):
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict) and row.get("split", "train") == "train"]


def _policy_stats(rows):
    total = {key: 0 for key in STAT_KEYS}
    total["audited_rows"] = 0
    for row in rows:
        stats = row.get("policy_stats") if isinstance(row, dict) else None
        if isinstance(stats, dict):
            total["audited_rows"] += 1
            for key in STAT_KEYS:
                if type(stats.get(key)) is int and stats[key] >= 0:
                    total[key] += stats[key]
    return total


def _metric_rows(rows, limit=32):
    keys = ("instance_id", "seed", "status", "feasible", "objective", "objective_sense", "gap",
            "process_wall_time", "wall_time", "solve_time", "n_nodes", "error", "verification_errors")
    result = []
    for row in rows[:limit] if limit is not None else rows:
        if not isinstance(row, dict):
            continue
        compact = {key: row[key] for key in keys if key in row}
        if "error" in compact:
            compact["error"] = _brief(compact["error"])
        if "verification_errors" in compact:
            compact["verification_errors"] = [_brief(item, 300) for item in compact["verification_errors"][:4]]
        if isinstance(row.get("policy_stats"), dict):
            compact["policy_stats"] = {key: value for key, value in row["policy_stats"].items()
                                       if key in STAT_KEYS and type(value) is int and value >= 0}
        result.append(compact)
    return result


def _fitness(rows, reference):
    if not isinstance(rows, list) or not rows:
        return None, "Missing train measurements"
    if any(not isinstance(row, dict) or row.get("split", "train") != "train" for row in rows):
        return None, "Benchmark must return train rows only"
    paired = reference and all("instance_id" in row and "seed" in row for row in reference)
    if paired and [(r.get("instance_id"), r.get("seed")) for r in rows] != [
            (r["instance_id"], r["seed"]) for r in reference]:
        return None, "Missing or unpaired train measurements"
    costs = []
    for index, row in enumerate(rows):
        if _policy_stats([row])["score_failures"]:
            return None, f"Train row {index} generated score failed; repair the scoring policy"
        if row.get("error") or row.get("verification_errors"):
            return None, _brief(row.get("error") or row["verification_errors"])
        if row.get("status") != "optimal" or row.get("feasible") is not True:
            return None, f"Train row {index} lacks verified optimal status ({_brief(row.get('status'), 80)})"
        cost = row.get("process_wall_time")
        if type(cost) not in (int, float) or not math.isfinite(cost) or cost < 0:
            return None, f"Train row {index} lacks finite process_wall_time"
        if paired:
            before = reference[index]
            old, new = before.get("objective"), row.get("objective")
            if before.get("status") == "optimal" and type(old) in (int, float):
                if (type(new) not in (int, float) or not math.isfinite(new)
                        or not math.isclose(old, new, rel_tol=1e-6, abs_tol=1e-6)
                        or before.get("objective_sense") != row.get("objective_sense")):
                    return None, f"Train row {index} differs from reference optimum"
        costs.append(cost)
    return sum(costs) / len(costs), None


def evolve_solver(*, node, context, parent: Path, workdir: Path, ask, benchmark, emit, config=None):
    """Return a standard proposal with the best measured compiled solver.

    ask(context, name, phase) -> standard proposal; benchmark(candidate, label)
    -> all train rows; emit(kind, **metadata). Calls and benchmarks are sequential.
    Each offspring gets at most one repair; one reflection runs between generations.
    """
    config = validate_config(config)
    parent, workdir = Path(parent), Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "policies").mkdir(exist_ok=True)
    (workdir / "candidates").mkdir(exist_ok=True)
    prefix = workdir.name
    # Intentionally exclude outer history/upstream: those can contain validation
    # measurements. The evolutionary search consumes train evidence exclusively.
    base = {key: context[key] for key in ("sources", "original_sources", "objective") if key in context}
    instances = context.get("instances", [])
    if isinstance(instances, dict):
        instances = instances.get("train", [])
    base["instances"] = _train_rows(instances)
    reference = _train_rows(context.get("measurements", []))
    base["measurements"] = _metric_rows(reference)
    trace = {"version": 1, "method": "MILP-Evo adaptation: measured island population with deterministic AST archive",
             "node_id": node.get("id"), "name": prefix, "config": config, "split": "train",
             "parent_sha256": fingerprint(parent), "status": "running", "events": [], "generations": [],
             "state": "starting", "generation": 0, "current_phase": None, "current_candidate": None,
             "counts": {"agent_calls": 0, "benchmarks": 0, "repairs": 0, "duplicates": 0, "reflections": 0},
             "limits": {"offspring": config["generations"] * config["population_size"],
                        "benchmarks": config["generations"] * config["population_size"] * (1 + config["repair_attempts"]),
                        "agent_calls": config["generations"] * config["population_size"] * (1 + config["repair_attempts"])
                                       + config["generations"] - 1}}
    records, population, archive, seen, migrations = {}, [], {}, {}, []
    reflection = ""

    def persist():
        trace["population"] = [summary(records[name]) for name in population]
        trace["archive"] = {cell: summary(records[name]) for cell, name in sorted(archive.items())}
        write_json(workdir / "evolution.json", trace)

    def summary(record):
        return {key: record[key] for key in ("name", "island", "generation", "fitness", "code_sha256", "cell", "policy_stats")}

    def record_event(event):
        trace["events"].append(event)
        persist()
        emit("evolution_candidate" if event["phase"] != "reflection" else "evolution_reflection",
             name=event["name"], node_id=node.get("id"), generation=event["generation"],
             phase=event["phase"], status=event["status"], fitness=event.get("fitness"), error=event.get("error"))

    def prompt(phase, generation, island, parents, failed=None):
        parent_rows = [{**summary(records[name]), "policy_source": records[name]["source"]} for name in parents]
        if not parent_rows:
            parent_rows = [{"name": "default_policy", "fitness": None, "policy_source": DEFAULT_POLICY}]
        state = {"phase": phase, "generation": generation, "generations": config["generations"], "island": island,
                 "policy_contract": POLICY_CONTRACT,
                 "objective": "Minimize mean process_wall_time on train; every row must be verified optimal.",
                 "instructions": "Propose only solver.py containing two pure functions cut_score(features) and branch_score(features). "
                                 "Do not propose configure, imports, I/O, loops, model access or changes to model/settings. "
                                 "The controller compiles these functions into fixed legal SCIP callbacks.",
                 "parents": parent_rows, "population": [summary(records[name]) for name in population],
                 "archive": {cell: summary(records[name]) for cell, name in sorted(archive.items())},
                 "recent_outcomes": [{key: event[key] for key in ("name", "phase", "status", "fitness", "error", "summary", "parents", "policy_stats", "warning")
                                      if key in event} for event in trace["events"][-12:]],
                 "reflection": reflection, "migrations": migrations}
        if phase == "repair":
            state["instructions"] += " Repair the failed policy while preserving its scoring idea."
            state["failed_policy"] = failed
        elif phase == "crossover":
            state["instructions"] += " Recombine useful cut/branch scoring ideas from both measured parents; retain a testable difference."
        elif phase == "mutation":
            state["instructions"] += " Mutate the selected measured policy using actual feedback; avoid previous duplicate policies."
        elif phase == "reflection":
            state["instructions"] = "Return files=[]; summarize actual measured successes/failures and suggest concrete next-generation mutations. Do not invent measurements."
        # Fresh JSON snapshots prevent callback mutation from changing retained evidence.
        return json.loads(json.dumps({**base, "evolution": state}, allow_nan=False))

    def attempt(name, phase, generation, island, parents, failed=None):
        event = {"name": name, "phase": phase, "generation": generation, "island": island,
                 "parents": parents, "fitness": None, "status": "failed", "repair": phase == "repair"}
        source = None
        received = False
        trace["counts"]["agent_calls"] += 1
        trace.update(state="asking", generation=generation, current_phase=phase, current_candidate=name)
        persist()
        try:
            proposal = ask(prompt(phase, generation, island, parents, failed), name, phase)
            received = True
            if not isinstance(proposal, dict):
                raise ValueError("Policy response must be a proposal object")
            event["summary"] = _brief(proposal.get("summary", ""))
            files = proposal.get("files")
            if isinstance(files, list) and len(files) == 1 and isinstance(files[0], dict):
                content = files[0].get("content")
                if isinstance(content, str) and len(content.encode("utf-8")) <= 50_000:
                    source = content
            validate_result(proposal)
            if proposal["approve"] is False:
                event["status"] = "rejected"
                record_event(event)
                return None
            if files == []:
                event["status"] = "no_change"
                record_event(event)
                return None
            if (not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict)
                    or files[0].get("path") != "solver.py" or not isinstance(files[0].get("content"), str)):
                raise ValueError("Policy proposal must contain exactly one solver.py scoring source")
            source = files[0]["content"]
            if len(source.encode("utf-8")) > 50_000:
                source = None
                raise ValueError("Policy source exceeds 50,000 bytes")
            (workdir / "policies" / (name + ".py")).write_text(source, encoding="utf-8")
            compiled = compile_policy(source)
            digest, cell = _descriptor(source)
            event.update(code_sha256=digest, cell=cell, policy_path="policies/" + name + ".py")
            if digest in seen:
                event.update(status="duplicate", duplicate_of=seen[digest])
                trace["counts"]["duplicates"] += 1
                record_event(event)
                return None
            seen[digest] = name
            candidate = copy_candidate(parent, workdir / "candidates" / name)
            (candidate / "solver.py").write_text(compiled, encoding="utf-8")
            trace["counts"]["benchmarks"] += 1
            trace["state"] = "benchmarking"
            persist()
            rows = benchmark(candidate, name)
            fitness, error = _fitness(rows, reference)
            metrics = _metric_rows(rows, limit=None) if isinstance(rows, list) else []
            write_json(candidate / "train_measurements.json", metrics)
            stats = _policy_stats(rows) if isinstance(rows, list) else _policy_stats([])
            event.update(fitness=fitness, measurements=metrics[:32], policy_stats=stats)
            if stats["cut_calls"] + stats["branch_calls"] == 0:
                event["warning"] = "No observed cut/branch callback calls; wall time does not establish policy effectiveness."
            if error:
                raise ValueError(error)
            record = {"name": name, "island": island, "generation": generation, "fitness": fitness,
                      "code_sha256": digest, "cell": cell, "source": source, "compiled": compiled, "policy_stats": stats}
            records[name] = record
            if cell not in archive or fitness < records[archive[cell]]["fitness"]:
                archive[cell] = name
            event["status"] = "measured"
            record_event(event)
            return None
        except Exception as exc:
            event["error"] = _brief(f"{type(exc).__name__}: {exc}")
            record_event(event)
            return {"source": source, "summary": event.get("summary", ""), "error": event["error"]} if received else None

    def select_population():
        ranked = sorted(records, key=lambda name: (records[name]["fitness"], name))
        selected = []
        for island in range(config["islands"]):
            quota = config["population_size"] // config["islands"] + (island < config["population_size"] % config["islands"])
            local, cells = [], set()
            eligible = [name for name in ranked if records[name]["island"] == island]
            for name in eligible:
                if records[name]["cell"] not in cells:
                    local.append(name)
                    cells.add(records[name]["cell"])
            local.extend(name for name in eligible if name not in local)
            selected.extend(local[:quota])
        selected.extend(name for name in ranked if name not in selected)
        return selected[:config["population_size"]]

    persist()
    for generation in range(1, config["generations"] + 1):
        emit("evolution_generation", name=prefix, node_id=node.get("id"), generation=generation, generations=config["generations"])
        for slot in range(config["population_size"]):
            island = slot % config["islands"]
            ranked = sorted(population, key=lambda name: (records[name]["fitness"], name))
            local = [name for name in ranked if records[name]["island"] == island]
            first = (local or ranked)[:1]
            donors = [m["policy"] for m in migrations if m["to"] == island and m["policy"] not in first]
            donors += [name for name in ranked if name not in first and name not in donors]
            donors += [name for name in archive.values() if name not in first and name not in donors]
            donors.sort(key=lambda name: (bool(first) and records[name]["cell"] == records[first[0]]["cell"],
                                          records[name]["fitness"], name))
            phase = "seed" if generation == 1 else "mutation"
            parents = first
            if generation > 1 and slot % 2 and first and donors:
                phase, parents = "crossover", first + donors[:1]
            name = f"{prefix}-g{generation}-c{slot + 1}"
            failed = attempt(name, phase, generation, island, parents)
            if failed and config["repair_attempts"]:
                trace["counts"]["repairs"] += 1
                attempt(name + "-repair", "repair", generation, island, parents, failed)
        population = select_population()
        trace["state"] = "between_generations"
        migrations = []
        if config["islands"] > 1:
            for island in range(config["islands"]):
                local = sorted([name for name in population if records[name]["island"] == island],
                               key=lambda name: (records[name]["fitness"], name))
                if local:
                    migrations.append({"from": island, "to": (island + 1) % config["islands"], "policy": local[0]})
        trace["generations"].append({"generation": generation, "population": [summary(records[name]) for name in population],
                                     "archive": {cell: summary(records[name]) for cell, name in sorted(archive.items())},
                                     "migrations": migrations})
        persist()
        if generation < config["generations"]:
            name = f"{prefix}-g{generation}-reflection"
            trace["counts"]["agent_calls"] += 1
            trace["counts"]["reflections"] += 1
            trace.update(state="asking", current_phase="reflection", current_candidate=name)
            persist()
            event = {"name": name, "phase": "reflection", "generation": generation, "parents": population[:],
                     "island": None, "status": "reflected", "fitness": None, "repair": False}
            try:
                proposal = ask(prompt("reflection", generation, None, []), name, "reflection")
                if not isinstance(proposal, dict) or proposal.get("files") != []:
                    raise ValueError("Reflection must return files=[]")
                reflection = _brief(proposal.get("summary", ""), 3000)
                event["summary"] = reflection
            except Exception as exc:
                event.update(status="failed", error=_brief(f"{type(exc).__name__}: {exc}"))
                reflection = "Reflection unavailable; use recorded measurements and failures."
            record_event(event)
    best = min(records.values(), key=lambda record: (record["fitness"], record["name"])) if records else None
    trace.update(status="completed", state="completed", selected=best["name"] if best else None,
                 selected_fitness=best["fitness"] if best else None)
    persist()
    emit("evolution_completed", name=prefix, node_id=node.get("id"), selected=trace["selected"], fitness=trace["selected_fitness"])
    risks = ["The generated solver.py replaces the parent's existing solver hook; prior heuristic hooks are not merged.",
             "Empirical training fitness is not a proof of speedup or model-family equivalence."]
    if best and best["policy_stats"]["cut_calls"] + best["policy_stats"]["branch_calls"] == 0:
        risks.append("No cut/branch callback calls were observed for the selected policy; timing alone does not establish policy effectiveness.")
    return {"summary": (f"Measured {len(records)} valid scoring policies; selected {best['name']} with mean train process wall time {best['fitness']:.6g}s."
                         if best else "No verified optimal train policy found; keep the parent solver unchanged."),
            "files": [{"path": "solver.py", "content": best["compiled"]}] if best else [],
            "assumptions": ["Selection uses training measurements only; outer correctness, validation and holdout gates remain required.",
                            "Diversity archive uses deterministic AST descriptors, an adaptation of the paper's LLM-rated archive."],
            "risks": risks, "approve": True}
