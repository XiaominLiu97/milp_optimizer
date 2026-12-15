"""Dependency-free validation and materialization of bounded exact source edits."""
import hashlib
import re

MAX_FILE_CHARS = 150_000
MAX_EDITS = 64
MAX_EDIT_PAYLOAD_CHARS = 300_000
EXACT_EDIT_PATHS = {"model.py", "mapping.py"}

FILE_PROPOSAL_SCHEMA = {
    "oneOf": [
        {"type": "object", "additionalProperties": False,
         "properties": {"path": {"type": "string"},
                        "content": {"type": "string", "maxLength": MAX_FILE_CHARS}},
         "required": ["path", "content"]},
        {"type": "object", "additionalProperties": False,
         "properties": {
             "path": {"type": "string", "enum": sorted(EXACT_EDIT_PATHS)},
             "base_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
             "edits": {"type": "array", "minItems": 1, "maxItems": MAX_EDITS,
                       "items": {"type": "object", "additionalProperties": False,
                                 "properties": {
                                     "old": {"type": "string", "minLength": 1, "maxLength": MAX_FILE_CHARS},
                                     "new": {"type": "string", "maxLength": MAX_FILE_CHARS}},
                                 "required": ["old", "new"]}}},
         "required": ["path", "base_sha256", "edits"]},
    ]
}


def source_sha256(text):
    """Hash the source string supplied to the agent, after sources() normalization."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_file_proposal(item, role=None):
    """Validate shape; storage independently enforces role, paths and parent hash."""
    if not isinstance(item, dict) or not isinstance(item.get("path"), str):
        raise ValueError("Each agent file must be an object with a string path")
    if set(item) == {"path", "content"}:
        if not isinstance(item["content"], str):
            raise ValueError("Candidate content must be a string")
        if len(item["content"]) > MAX_FILE_CHARS:
            raise ValueError("Candidate file exceeds 150,000 characters")
        return item
    if set(item) != {"path", "base_sha256", "edits"}:
        raise ValueError("Each agent file requires either path/content or path/base_sha256/edits")
    if role is not None and role != "formulation":
        raise ValueError("Exact source edits are available only to formulation agents")
    if item["path"] not in EXACT_EDIT_PATHS:
        raise ValueError("Exact source edits may target only model.py or mapping.py")
    digest = item["base_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("base_sha256 must be the supplied lowercase SHA-256 digest")
    edits = item["edits"]
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise ValueError("Exact source edits require 1..64 replacements")
    total = 0
    for edit in edits:
        if (not isinstance(edit, dict) or set(edit) != {"old", "new"}
                or not isinstance(edit["old"], str) or not isinstance(edit["new"], str)):
            raise ValueError("Each exact edit requires string old/new fields")
        if not edit["old"]:
            raise ValueError("Exact edit old text cannot be empty")
        if max(len(edit["old"]), len(edit["new"])) > MAX_FILE_CHARS:
            raise ValueError("Exact edit text exceeds 150,000 characters")
        total += len(edit["old"]) + len(edit["new"])
    if total > MAX_EDIT_PAYLOAD_CHARS:
        raise ValueError("Exact edit payload exceeds 300,000 characters")
    return item


def materialize_file_proposal(item, base_text, *, role):
    """Apply disjoint unique matches against one immutable, hash-checked source."""
    validate_file_proposal(item, role=role)
    if "content" in item:
        return item["content"]
    if not isinstance(base_text, str):
        raise ValueError("Exact source edits require an existing parent file; use content for a new file")
    if source_sha256(base_text) != item["base_sha256"]:
        raise ValueError(f"Exact edit base_sha256 does not match parent {item['path']}")
    spans = []
    for edit in item["edits"]:
        old = edit["old"]
        start = base_text.find(old)
        # Advance one character, not len(old), to detect overlapping occurrences.
        if start < 0 or base_text.find(old, start + 1) >= 0:
            raise ValueError("Exact edit old text must occur exactly once in the original parent file")
        spans.append((start, start + len(old), edit["new"]))
    spans.sort(key=lambda span: span[0])
    if any(right[0] < left[1] for left, right in zip(spans, spans[1:])):
        raise ValueError("Exact edit source ranges must not overlap")
    pieces, cursor = [], 0
    for start, end, new in spans:
        pieces.extend((base_text[cursor:start], new))
        cursor = end
    pieces.append(base_text[cursor:])
    content = "".join(pieces)
    if len(content) > MAX_FILE_CHARS:
        raise ValueError("Candidate file exceeds 150,000 characters after exact edits")
    return content
