"""Small, strict artifact boundary between agents and executable candidates."""
import hashlib
import json
from pathlib import Path
import shutil

from .proposal_edits import materialize_file_proposal, validate_file_proposal

FILES = {"model.py", "mapping.py", "solver.py", "settings.json", "domain.json"}
EDITABLE = {
    "formulation": {"model.py", "mapping.py"},
    "tuning": {"settings.json"},
    "heuristic": {"solver.py"},
}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def sources(path):
    result = {}
    for name in sorted(FILES):
        file = Path(path) / name
        if file.is_symlink():
            raise ValueError(f"Symlinks not supported: {file}")
        if file.is_file():
            result[name] = file.read_text(encoding="utf-8-sig")
    if "model.py" not in result or "domain.json" not in result:
        raise ValueError("Project must contain model.py and domain.json")
    if sum(len(v) for v in result.values()) > 200_000:
        raise ValueError("Source exceeds prototype's 200,000 character context limit; split/adapt the model first")
    return result


def fingerprint(path):
    return {k: hashlib.sha256(v.encode()).hexdigest() for k, v in sources(path).items()}


def copy_candidate(source, destination):
    return _write_candidate(sources(source), destination)


def _write_candidate(payload, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    for name, content in payload.items():
        (destination / name).write_text(content, encoding="utf-8")
    return destination


def apply_proposal(parent, destination, role, proposal, *, tuning_mode="parameters"):
    changes = proposal["files"]
    allowed = EDITABLE.get(role, set())
    if tuning_mode not in {"parameters", "milp_evo", "ldst"}:
        raise ValueError("Unknown tuning mode")
    if tuning_mode == "milp_evo":
        if role != "tuning":
            raise ValueError("MILP-Evo is available only for tuning proposals")
        allowed = {"solver.py"}
    seen = set()
    if not changes:
        raise ValueError("No candidate files proposed")
    if not isinstance(changes, list):
        raise ValueError("Candidate files must be a list")
    parent_payload = sources(parent)
    materialized = {}
    for item in changes:
        validate_file_proposal(item, role=role)
        name = item["path"]
        if name not in allowed or name in seen:
            raise ValueError(f"Agent {role} cannot edit {name!r}")
        content = materialize_file_proposal(item, parent_payload.get(name), role=role)
        seen.add(name)
        if name.endswith(".py"):
            compile(content, name, "exec")
        else:
            settings = json.loads(content)
            if not isinstance(settings, dict):
                raise ValueError("settings.json must be an object")
        materialized[name] = content
    payload = {**parent_payload, **materialized}
    if sum(len(text) for text in payload.values()) > 200_000:
        raise ValueError("Candidate sources exceed the 200,000 character context limit")
    # Materialize and validate the entire proposal before creating any artifact.
    return _write_candidate(payload, destination)
