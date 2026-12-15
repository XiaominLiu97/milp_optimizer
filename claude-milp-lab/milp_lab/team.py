"""Editable team design, executable dependencies and explicit context routing."""
from __future__ import annotations

import copy
import os
from pathlib import Path, PurePosixPath
import re

from .agents import ClaudeBackend, ROLE_INSTRUCTIONS
from .formulation_reference import FORMULATION_PROMPT_SUFFIX, FORMULATION_REFERENCE
from .storage import FILES, sources

MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
FORMULATION_SKILL = "llm4mip-formulation"


def effective_model(node, backend_config=None):
    """Resolve a node override before the experiment default and local alias."""
    model = node.get("model") or (backend_config or {}).get("model") or os.environ.get("ANTHROPIC_MODEL") or "milp-agent"
    if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        raise ValueError("模型名称只能包含字母、数字和 . _ : / @ + -，最多 200 字符")
    return model

CONTEXT_KEYS = ["sources", "original_sources", "candidate_sources", "instances", "measurements",
                "reference_measurements", "diagnostic", "history", "upstream", "proposal",
                "objective", "solver_versions", "release", "reference_material", "loop_state"]
PROPOSER_ROLES = {"formulation", "tuning", "heuristic"}
EVOLUTION_DEFAULTS = {"generations": 2, "population_size": 2, "islands": 2, "repair_attempts": 1}


def validate_evolution_settings(value):
    limits = {"generations": (1, 5), "population_size": (2, 6), "islands": (1, 6), "repair_attempts": (0, 1)}
    if not isinstance(value, dict) or set(value) != set(limits):
        raise ValueError("MILP-Evo requires generations, population_size, islands and repair_attempts")
    for key, (low, high) in limits.items():
        if type(value[key]) is not int or not low <= value[key] <= high:
            raise ValueError(f"MILP-Evo {key} must be an integer in {low}..{high}")
    if value["islands"] > value["population_size"]:
        raise ValueError("MILP-Evo islands cannot exceed population_size")
    return dict(value)
NO_TOOL_ACCESS = "No shell, network or filesystem access."
SKILL_TOOL_ACCESS = (
    "No shell, network, environment or candidate filesystem access. "
    "The only tool exception is invoking the configured native Skill and using Read "
    "on its installed skill resources. Do not read project files, candidate files, "
    "credentials or arbitrary filesystem paths.")
CONTRACT = ("model.py: build_model(params)->pyscipopt.Model with unique original variable names; "
            "mapping.py: map_solution(params,values)->all original variables; "
            "solver.py: configure(model,params)->None; settings.json: flat SCIP parameters. "
            "Preserve original parameter domain, objective sense and objective value. "
            "No shell, network or filesystem access. Evaluation policy is controlled outside agents. "
            "When history/loop_state is supplied, use previous rejection and no-change evidence to "
            "choose a new justified experiment; do not repeat an unchanged proposal without new evidence. "
            "For proposer roles, approve=true with files=[] is a safe no-change result that retains "
            "the candidate base; approve=false rejects an invalid or unsupported proposed transformation, "
            "not merely a failure to find improvement.")


def selected_skills(node):
    """Validate a fixed native package selection, never a user-supplied path."""
    skills = node.get("skills", [])
    if (not isinstance(skills, list) or len(skills) > 1
            or any(not isinstance(skill, str) or skill != FORMULATION_SKILL for skill in skills)
            or (skills and node.get("role") != "formulation")):
        raise ValueError("skills may contain llm4mip-formulation once, for formulation agents only")
    return list(skills)


def default_team():
    labels = {"diagnostic": "瓶颈诊断", "formulation": "模型重构", "tuning": "SCIP 调优",
              "heuristic": "专用算法", "verifier": "正确性审查", "reporter": "实验报告"}
    positions = {"diagnostic": (80, 260), "formulation": (400, 70), "tuning": (400, 260),
                 "heuristic": (400, 450), "verifier": (730, 260), "reporter": (1050, 260)}
    nodes = []
    for role in ROLE_INSTRUCTIONS:
        deps = [] if role == "diagnostic" else (["diagnostic"] if role in PROPOSER_ROLES
                else (["formulation", "tuning", "heuristic"] if role == "verifier" else ["verifier"]))
        nodes.append({"id": role, "label": labels[role], "role": role, "enabled": True,
                      "prompt": ROLE_INSTRUCTIONS[role] + (FORMULATION_PROMPT_SUFFIX if role == "formulation" else ""),
                      "reference": FORMULATION_REFERENCE if role == "formulation" else "",
                      "skills": [FORMULATION_SKILL] if role == "formulation" else [],
                      "tuning_mode": "ldst" if role == "tuning" else "parameters", "ldst": {"trials": 10, "max_edits": 5}, "evolution": dict(EVOLUTION_DEFAULTS),
                      "upstream_failure_policy": "skip",
                      "workspace": role, "model": "",
                      "context": list(CONTEXT_KEYS), "source_files": sorted(FILES),
                      "depends_on": deps, "base_from": "champion",
                      "position": {"x": positions[role][0], "y": positions[role][1]}})
    return {"version": 1, "name": "MILP 专用求解团队", "nodes": nodes}


def validate_team(team):
    if not isinstance(team, dict) or team.get("version") != 1:
        raise ValueError("Team version must be 1")
    team = copy.deepcopy(team)
    if not isinstance(team.get("name"), str) or not 1 <= len(team["name"]) <= 120:
        raise ValueError("团队名称需要 1–120 个字符")
    nodes = team.get("nodes")
    if not isinstance(nodes, list) or not 3 <= len(nodes) <= 24:
        raise ValueError("团队需要 3–24 个 agent（诊断、至少一个候选、审查）")
    lookup, workspaces = {}, set()
    allowed = {"id", "label", "role", "enabled", "prompt", "workspace", "context", "source_files",
               "depends_on", "base_from", "position", "model", "reference", "skills", "tuning_mode", "evolution",
               "upstream_failure_policy", "ldst"}
    for node in nodes:
        if isinstance(node, dict):
            node.setdefault("ldst", {"trials": 10, "max_edits": 5})
            node.setdefault("model", "")  # Existing version-1 teams inherit the default.
            node.setdefault("reference", "")  # Legacy/custom teams are not silently rewritten.
            node.setdefault("skills", [])  # Existing teams must opt into native tools explicitly.
            node.setdefault("tuning_mode", "parameters")
            node.setdefault("evolution", dict(EVOLUTION_DEFAULTS))
            node.setdefault("upstream_failure_policy", "skip")
        if not isinstance(node, dict) or set(node) != allowed:
            raise ValueError("Agent 字段不完整或包含未知字段")
        name = node["id"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name) or name in lookup:
            raise ValueError("Agent ID 必须唯一，使用小写字母、数字、短横线或下划线")
        if node["role"] not in ROLE_INSTRUCTIONS or type(node["enabled"]) is not bool:
            raise ValueError(f"{name}: invalid role/enabled")
        node["skills"] = selected_skills(node)
        if not isinstance(node["tuning_mode"], str) or node["tuning_mode"] not in {"parameters", "milp_evo", "ldst"} or (
                node["tuning_mode"] in {"milp_evo", "ldst"} and node["role"] != "tuning"):
            raise ValueError("MILP-Evo mode is available only for SCIP tuning nodes")
        from .ldst import validate_config as validate_ldst
        node["ldst"] = validate_ldst(node["ldst"])
        node["evolution"] = validate_evolution_settings(node["evolution"])
        policy = node["upstream_failure_policy"]
        if not isinstance(policy, str) or policy not in {"skip", "champion"} or (
                policy == "champion" and node["role"] not in {"tuning", "heuristic"}):
            raise ValueError("Champion fallback is available only for tuning and backend nodes")
        if not isinstance(node["model"], str):
            raise ValueError(f"{name}: model must be a string; empty means inherit")
        effective_model(node)
        if not isinstance(node["label"], str) or not 1 <= len(node["label"]) <= 80:
            raise ValueError(f"{name}: invalid label")
        if not isinstance(node["prompt"], str) or "\x00" in node["prompt"] or not node["prompt"].strip() or len(node["prompt"]) > 40000:
            raise ValueError(f"{name}: prompt must contain 1–40000 characters")
        if not isinstance(node["reference"], str) or "\x00" in node["reference"] or len(node["reference"]) > 20000:
            raise ValueError(f"{name}: reference must contain 0–20000 characters without NUL")
        workspace = node["workspace"]
        if (not isinstance(workspace, str) or not workspace or len(workspace) > 160 or "\x00" in workspace or "\\" in workspace
                or ":" in workspace or PurePosixPath(workspace).is_absolute()
                or any(part in {"", ".", ".."} for part in workspace.split("/"))):
            raise ValueError(f"{name}: 工作区必须是实验目录内的相对路径，不能包含 ..")
        if workspace in workspaces:
            raise ValueError("每个 agent 需要独立的工作区路径")
        workspaces.add(workspace)
        for key, pool in (("context", set(CONTEXT_KEYS)), ("source_files", FILES)):
            value = node[key]
            if not isinstance(value, list) or any(not isinstance(x, str) for x in value) or len(value) != len(set(value)) or not set(value) <= pool:
                raise ValueError(f"{name}: invalid {key}")
        if not isinstance(node["depends_on"], list) or any(not isinstance(x, str) for x in node["depends_on"]):
            raise ValueError(f"{name}: dependencies must be node IDs")
        if len(node["depends_on"]) != len(set(node["depends_on"])) or name in node["depends_on"]:
            raise ValueError(f"{name}: duplicate/self dependencies")
        pos = node["position"]
        if not isinstance(pos, dict) or set(pos) != {"x", "y"} or any(type(v) not in (int, float) or not -10000 <= v <= 10000 for v in pos.values()):
            raise ValueError(f"{name}: invalid canvas position")
        lookup[name] = node
    active = {key: node for key, node in lookup.items() if node["enabled"]}
    for role in ("diagnostic", "verifier"):
        if sum(n["role"] == role for n in active.values()) != 1:
            raise ValueError("必须启用且仅启用一个诊断 agent 和一个审查 agent")
    if sum(n["role"] == "reporter" for n in active.values()) > 1:
        raise ValueError("最多启用一个报告 agent")
    if not any(n["role"] in PROPOSER_ROLES for n in active.values()):
        raise ValueError("至少需要启用一个模型、调优或算法 agent")
    rank = {"diagnostic": 0, "formulation": 1, "tuning": 1, "heuristic": 1, "verifier": 2, "reporter": 3}
    for name, node in lookup.items():
        if any(dep not in lookup for dep in node["depends_on"]):
            raise ValueError(f"{name}: dependency references missing agent")
        if any(rank[lookup[dep]["role"]] > rank[node["role"]] for dep in node["depends_on"]):
            raise ValueError("流程必须遵循诊断 → 候选 → 审查 → 报告；候选之间可任意无环依赖")
        if node["role"] == "diagnostic" and node["depends_on"]:
            raise ValueError("诊断 agent 是流程入口，不能有上游依赖")
        if not isinstance(node["base_from"], str):
            raise ValueError(f"{name}: invalid base_from")
        if node["base_from"] != "champion":
            base = active.get(node["base_from"])
            if node["role"] not in PROPOSER_ROLES or not base or base["role"] not in PROPOSER_ROLES:
                raise ValueError("候选基底只能是当前最佳版本或已启用的上游候选 agent")
            if node["base_from"] not in node["depends_on"]:
                raise ValueError("继承上游候选时，必须同时添加对该 agent 的依赖")
    visited, remaining = set(), dict(active)
    while remaining:
        ready = [name for name, n in remaining.items() if set(n["depends_on"]) & set(active) <= visited]
        if not ready:
            raise ValueError("流程存在循环依赖，请移除构成环的连接")
        for name in ready:
            visited.add(name)
            del remaining[name]
    def ancestors(name):
        found, pending = set(), list(active[name]["depends_on"])
        while pending:
            dep = pending.pop()
            if dep in active and dep not in found:
                found.add(dep)
                pending.extend(active[dep]["depends_on"])
        return found
    diagnostic = next(n["id"] for n in active.values() if n["role"] == "diagnostic")
    verifier = next(n["id"] for n in active.values() if n["role"] == "verifier")
    proposers = {n["id"] for n in active.values() if n["role"] in PROPOSER_ROLES}
    if any(diagnostic not in ancestors(name) for name in proposers):
        raise ValueError("每个候选 agent 需要直接或间接连接到诊断入口")
    if not proposers <= ancestors(verifier):
        raise ValueError("所有已启用候选都需要直接或间接连接到审查 agent")
    for node in active.values():
        if node["role"] == "reporter" and verifier not in ancestors(node["id"]):
            raise ValueError("报告 agent 必须依赖审查 agent")
    # Required experimental stages are fixed; visual dependencies between candidates control scheduling.
    return team


def proposal_layers(team):
    nodes = [n for n in team["nodes"] if n["enabled"] and n["role"] in PROPOSER_ROLES]
    remaining = {n["id"]: n for n in nodes}
    visited = {n["id"] for n in team["nodes"] if n["role"] == "diagnostic"}
    all_active = {n["id"] for n in team["nodes"] if n["enabled"]}
    layers = []
    while remaining:
        ready = [n for n in remaining.values() if set(n["depends_on"]) & all_active <= visited]
        if not ready:
            raise ValueError("Candidate dependency cycle")
        layers.append(ready)
        for node in ready:
            visited.add(node["id"])
            del remaining[node["id"]]
    return layers


def prepare_context(node, context, upstream=None):
    skills = selected_skills(node)
    source = {**context, "upstream": upstream or {}}
    source.pop("reference_material", None)
    if node.get("reference"):
        source["reference_material"] = node["reference"]
    result = {key: copy.deepcopy(source[key]) for key in node["context"] if key in source}
    for key in ("sources", "original_sources", "candidate_sources"):
        if key in result:
            result[key] = {name: text for name, text in result[key].items() if name in node["source_files"]}
    result["contract"] = CONTRACT.replace(NO_TOOL_ACCESS, SKILL_TOOL_ACCESS) if skills else CONTRACT
    result["agent"] = {"id": node["id"], "role": node["role"], "workspace": node["workspace"],
                       "model": node.get("model", ""), "skills": skills,
                       "tuning_mode": node.get("tuning_mode", "parameters"),
                       "upstream_failure_policy": node.get("upstream_failure_policy", "skip")}
    if 'upstream_fallback' in source:
        result['upstream_fallback'] = copy.deepcopy(source['upstream_fallback'])
    if node.get("tuning_mode") == "milp_evo":
        result["agent"]["evolution_budget"] = copy.deepcopy(node.get("evolution", EVOLUTION_DEFAULTS))
        if "evolution" in source:
            result["evolution"] = copy.deepcopy(source["evolution"])
        result["contract"] += (
            " Selected MILP-Evo mode uses two pure scoring functions in solver.py; "
            "the controller supplies the fixed cut/branch callbacks. No settings.json changes. "
            "The evolution field is mandatory execution context for this selected mode.")
    if node.get("tuning_mode") == "ldst":
        from .ldst import INSTRUCTIONS
        result["agent"]["ldst_budget"] = copy.deepcopy(node["ldst"])
        if "ldst" in source:
            result["ldst"] = copy.deepcopy(source["ldst"])
        result["contract"] += " " + INSTRUCTIONS
    return result


def preview_node(team, node_id, project: Path, config=None):
    from .orchestrator import DEFAULTS, load_project
    team = validate_team(team)
    node = next((n for n in team["nodes"] if n["id"] == node_id), None)
    if node is None:
        raise ValueError("Unknown agent")
    model = effective_model(node, (config or DEFAULTS).get("claude", {}))
    node = {**node, "model": model}
    project = Path(project).resolve()
    instances = load_project(project)
    base = sources(project)
    context = {"sources": base, "original_sources": base, "candidate_sources": base,
               "instances": instances["train"], "measurements": [], "reference_measurements": [],
               "diagnostic": {}, "history": [], "proposal": {}, "objective": config or DEFAULTS,
               "solver_versions": {}, "release": {},
               "loop_state": {"round_id": 1, "max_rounds": (config or DEFAULTS).get("rounds", DEFAULTS["rounds"]),
                              "champion": "baseline", "champion_validation_speedup": 1.0,
                              "no_improvement_rounds": 0, "history_records_total": 0,
                              "history_records_supplied": 0}}
    by_role = {
        "diagnostic": {"sources", "original_sources", "instances", "measurements", "reference_measurements",
                       "diagnostic", "objective", "solver_versions", "loop_state", "history"},
        "verifier": {"original_sources", "candidate_sources", "instances", "proposal", "measurements", "reference_measurements", "loop_state", "history"},
        "reporter": {"release", "history"},
    }
    possible = by_role.get(node["role"], {"sources", "original_sources", "instances", "measurements",
                                         "diagnostic", "history", "objective", "solver_versions", "loop_state"})
    if node["role"] == "formulation":
        possible = possible | {"reference_measurements"}
    context = {key: value for key, value in context.items() if key in possible}
    active_ids = {n["id"] for n in team["nodes"] if n["enabled"]}
    prepared = prepare_context(node, context, {dep: {"summary": "运行时由上游结果填充（可能包含提案代码）"}
                                             for dep in node["depends_on"] if dep in active_ids})
    return {"context": prepared, "model": model, "system_prompt": ClaudeBackend._system_prompt(node["role"], node["prompt"], node.get("skills", []), node.get("tuning_mode", "parameters")),
            "workspace": f"<run>/workspaces/{node['workspace']}/<invocation>",
            "summary": "预览使用真实训练输入；测量、上游答复、运行历史和轮次状态为示例/占位，执行时填入实际记录。参考资料由本节点内容及可见性开关决定。agent.skills 记录原生 Skill 选择，不代表已经加载；实际加载证据以运行记录为准。验证/测试实例不会发送给 agent。"}
