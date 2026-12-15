"""Read an explicitly pinned project-local formulation proposal, without executing it."""
import hashlib
import json
from pathlib import Path


def _read(folder, name, limit):
    path = folder / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"Invalid seed file: {name}")
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Seed file too large: {name}")
    return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def load_seed(project, reference_hash):
    folder = Path(project) / "seed_candidate"
    if folder.is_symlink():
        raise ValueError("Symbolic link in seed folder")
    if not folder.exists():
        return None
    names = ("model.py", "mapping.py")
    if not folder.is_dir() or {f.name for f in folder.iterdir()} != {*names, "manifest.json"}:
        raise ValueError("Expected seed manifest, model.py and mapping.py")
    manifest = json.loads(_read(folder, "manifest.json", 16384))
    if (not isinstance(manifest, dict) or set(manifest) != {"version", "reference_sha256", "candidate_sha256"}
            or type(manifest["version"]) is not int or manifest["version"] != 1
            or manifest["reference_sha256"] != reference_hash):
        raise ValueError("Seed reference or manifest version mismatch")
    text = {name: _read(folder, name, 600000) for name in names}
    if any(len(s)>150000 for s in text.values()) or sum(map(len, text.values()))>200000:
        raise ValueError("Seed source exceeds project limits")
    digests = {k: hashlib.sha256(v.encode("utf-8")).hexdigest() for k, v in text.items()}
    if digests != manifest["candidate_sha256"]:
        raise ValueError("Seed candidate fingerprint mismatch")
    proposal = {"approve": True, "files": [{"path": k, "content": v} for k, v in text.items()],
                "summary": "Local pinned formulation seed from seed_candidate/; no generation call.",
                "assumptions": [], "risks": ["Candidate must pass the regular original-model and speed checks."]}
    return manifest, proposal


def describe_seed(proposal):
    # Only the node's chosen sources/candidate_sources may expose the code. Do
    # not smuggle source text to downstream agents via proposal or upstream.
    return {**proposal, "files": [{"path": f["path"]} for f in proposal["files"]]}
