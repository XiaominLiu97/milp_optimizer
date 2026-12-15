"""Pinned native Claude Code skills, copied into each invocation workspace."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil


SKILL_ID = "llm4mip-formulation"
SKILL_COMMAND = "llm4mip-formulation:mip-formulation"
PACKAGE_ROOT = Path(__file__).parent / "skill_packages"
SKILL_INSTRUCTIONS = (
    "\n[Installed formulation skill]\n"
    "Use the explicitly invoked LLM4MIP formulation skill. The Read tool is "
    "available only for installed skill documents in this invocation workspace; "
    "this is the sole exception to the context's no-filesystem rule. Model sources "
    "remain the supplied context, with its selected visibility. Do not seek other "
    "models, instances or experiment files. The upstream dual skill is reference "
    "material: this task requires an exact production MILP with original-variable "
    "lifting, not only a global bound. Use SCIP, the existing budget and structured "
    "proposal contract. Do not execute the upstream scripts or solver workflow.\n")


def validate_skills(value, role=None):
    if (not isinstance(value, list) or any(not isinstance(item, str) for item in value)
            or len(value) > 1 or any(item != SKILL_ID for item in value)):
        raise ValueError("skills must be [] or ['llm4mip-formulation']")
    if value and role is not None and role != "formulation":
        raise ValueError("LLM4MIP formulation skill is only available to formulation agents")
    return list(value)


def snapshot_skill(workdir: Path):
    """Verify the shipped inventory before giving Claude access to its private copy."""
    source = PACKAGE_ROOT / SKILL_ID
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Installed formulation skill package is missing or linked")
    manifest_path = source / "manifest.json"
    if manifest_path.is_symlink():
        raise ValueError("Skill manifest must not be a symbolic link")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files")
    if manifest.get("id") != SKILL_ID or not isinstance(files, dict) or not files:
        raise ValueError("Invalid installed skill manifest")
    inventory = set()
    total = 0
    for item in source.rglob("*"):
        if item.is_symlink():
            raise ValueError("Skill packages must not contain symbolic links")
        if item.is_file() and item != manifest_path:
            inventory.add(item.relative_to(source).as_posix())
    if inventory != set(files):
        raise ValueError("Skill package inventory differs from the installed manifest")
    for name, digest in files.items():
        path = PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or "\\" in name
                or ":" in name or path.suffix not in {".md", ".json"}):
            raise ValueError("Invalid skill resource path")
        content = (source / name).read_bytes()
        total += len(content)
        if total > 2_000_000 or hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("Skill resource integrity check failed")
    workdir = workdir.resolve(strict=True)
    parent = workdir / "skill-packages"
    if parent.is_symlink():
        raise ValueError("Skill workspace must not be a symbolic link")
    parent.mkdir(exist_ok=True)
    target = parent / SKILL_ID
    # Invocation directories are unique. Refuse to merge into an existing package.
    shutil.copytree(source, target)
    audit = {"id": SKILL_ID, "version": manifest.get("version"),
             "command": SKILL_COMMAND, "load_method": "native_slash_command",
             "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
             "resource_count": len(files), "package": str(target),
             "runtime_scope": "restricted_invocation_workspace"}
    (workdir / "skill_manifest.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target, audit
