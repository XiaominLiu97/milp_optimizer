"""Production entry point; this module never calls an LLM."""
from __future__ import annotations

import argparse
from collections import OrderedDict
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from threading import RLock

from jsonschema.validators import validator_for

ROOT = Path(__file__).resolve().parent
_EXPECTED_MESH_FILES = {'model.py': '22b2e936936e04057b919dbec4cf8895363572ef6c498cff5497f6d87659a4d4', 'mapping.py': '0a8ed60e3900e96d7fb309299a3d5176b617f5c7bfd5a44fd28787f6c5e94f0b', 'domain.json': 'a36904a4fb97f47d822c0fea7b2375364b8a31abe515f29727b4c2bd1045605d', 'settings.json': 'ca3d163bab055381827226140568f3bef7eaac187cebd76878e0b63e9e442356'}


def _reject_constant(value):
    raise ValueError("Non-finite JSON number: " + value)


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=_reject_constant)


def _check_bundle(copy_to=None):
    manifest = _read_json(ROOT / "manifest.json")
    for relative, expected in manifest["sha256"].items():
        name = Path(relative)
        if name.is_absolute() or ".." in name.parts:
            raise ValueError("Invalid bundle path: " + relative)
        path = ROOT / name
        resolved = path.resolve()
        if path.is_symlink() or ROOT not in resolved.parents or not path.is_file():
            raise ValueError("Invalid bundle file: " + relative)
        data = path.read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected:
            raise ValueError("Bundle checksum mismatch: " + relative)
        if copy_to is not None:
            target = copy_to / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    return manifest


def _limit(time_limit):
    if isinstance(time_limit, bool) or not isinstance(time_limit, (int, float)):
        raise ValueError("time_limit must be a positive finite number")
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("time_limit must be a positive finite number")
    return float(time_limit)


def _configuration(root):
    schema = _read_json(root / "reference" / "domain.json")
    validator_class = validator_for(schema)
    validator_class.check_schema(schema)
    policy = _read_json(root / "policy.json")
    gap = policy["gap_limit"]
    seed = policy["seed"]
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or not math.isfinite(gap) or gap < 0:
        raise ValueError("Bundle gap_limit must be a finite nonnegative number")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2147483647:
        raise ValueError("Bundle seed must be an integer between 0 and 2147483647")
    return validator_class(schema), gap, seed


def _specializer(root, manifest):
    name = "teccl_mesh_exact.py"
    digests = manifest["sha256"]
    if (manifest.get("specialization_module") != name or name not in digests
            or len(_EXPECTED_MESH_FILES) != 4):
        return None
    # Only the exporter attaches this module, after pinning both models. Require a
    # manifest entry for every pinned component before executing the optional code.
    for folder in ("reference", "candidate"):
        if (root / folder / "solver.py").exists():
            return None
        for file, pin in _EXPECTED_MESH_FILES.items():
            key = folder + "/" + file
            if key not in digests:
                return None
            if digests[key] != pin:
                normalized = (root / key).read_bytes().replace(b"\r\n", b"\n")
                if hashlib.sha256(normalized).hexdigest() != pin:
                    return None
    return runpy.run_path(str(root / name))["try_solve"]


def _run_worker(root, params, time_limit, gap, seed):
    request = {"operation": "solve", "candidate_dir": str(root / "candidate"),
               "reference_dir": str(root / "reference"), "params": params,
               "time_limit": float(time_limit), "gap_limit": float(gap), "seed": seed}
    env = {key: value for key, value in os.environ.items()
           if not any(marker in key.upper() for marker in
                      ("ANTHROPIC", "OPENAI", "UPSTREAM", "GATEWAY", "API_KEY", "TOKEN", "SECRET", "PASSWORD"))}
    env["PYTHONIOENCODING"] = "utf-8"
    with tempfile.TemporaryDirectory(prefix="milp-solve-") as temporary:
        request_path = Path(temporary) / "request.json"
        output_path = Path(temporary) / "result.json"
        request_path.write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        try:
            completed = subprocess.run(
                [sys.executable, str(root / "runtime_worker.py"),
                 str(request_path), str(output_path)],
                cwd=root, env=env, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=float(time_limit) + 60, check=False)
        except subprocess.TimeoutExpired:
            return {"status": "error", "feasible": False,
                    "error": "Production worker exceeded its process deadline",
                    "verification_errors": ["worker_timeout"]}
        if not output_path.is_file():
            return {"status": "error", "feasible": False,
                    "error": "Production worker did not produce a result (exit %s)" % completed.returncode,
                    "verification_errors": ["missing_worker_result"]}
        result = _read_json(output_path)
        if not isinstance(result, dict):
            raise ValueError("Worker result must be a JSON object")
        return result


def _once(params, time_limit, specialization):
    time_limit = _limit(time_limit)
    manifest = _check_bundle()
    params = json.loads(json.dumps(params, allow_nan=False))
    validator, gap, seed = _configuration(ROOT)
    validator.validate(params)
    exact = _specializer(ROOT, manifest) if specialization else None
    if exact is not None:
        result = exact(params)
        if result is not None:
            return result
    return _run_worker(ROOT, params, time_limit, gap, seed)


def solve(params: dict, time_limit: float = 30) -> dict:
    """Always solve with SCIP and independently verify incumbents on the original model."""
    return _once(params, time_limit, False)


def solve_specialized(params: dict, time_limit: float = 30) -> dict:
    """Use a certified family solver when available, otherwise the verified SCIP path."""
    return _once(params, time_limit, True)


def _cacheable(result):
    return (result.get("status") == "optimal" and result.get("feasible") is True
            and result.get("verification_errors") == [] and not result.get("error")
            and result.get("original_objective") is not None
            and result.get("gap") == 0 and "mapped_solution" in result
            and not result.get("policy_stats", {}).get("score_failures"))


class _Session:
    def __init__(self, max_entries, max_bytes, use_specialization):
        for limit in (max_entries, max_bytes):
            if type(limit) is not int or limit < 0:
                raise ValueError("Session cache bounds must be nonnegative integers")
        self._temp = tempfile.TemporaryDirectory(prefix="milp-release-")
        self._root = Path(self._temp.name)
        try:
            manifest = _check_bundle(copy_to=self._root)
            self._validator, self._gap, self._seed = _configuration(self._root)
            self._exact = _specializer(self._root, manifest) if use_specialization else None
        except BaseException:
            self._temp.cleanup()
            raise
        self._entries, self._max_bytes = max_entries, max_bytes
        self._cache = OrderedDict()
        self._lock = RLock()
        self._bytes = self._hits = self._misses = 0
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._cache.clear()
                self._bytes = 0
                self._temp.cleanup()

    def cache_info(self):
        with self._lock:
            return {"hits": self._hits, "misses": self._misses, "entries": len(self._cache),
                    "bytes": self._bytes}

    def solve(self, params: dict, time_limit: float = 30) -> dict:
        time_limit = _limit(time_limit)
        # Preserve object iteration order because an arbitrary Python model may observe it.
        wire = json.dumps(params, allow_nan=False, separators=(",", ":")).encode("ascii")
        key = (wire, time_limit)
        with self._lock:
            if self._closed:
                raise RuntimeError("Solver session is closed")
            cached = self._cache.get(key)
            if cached is not None:
                self._hits += 1
                self._cache.move_to_end(key)
                return json.loads(cached)
            self._misses += 1
            params = json.loads(wire)
            self._validator.validate(params)
            result = self._exact(params) if self._exact is not None else None
            if result is None:
                result = _run_worker(self._root, params, time_limit, self._gap, self._seed)
            if self._entries and self._max_bytes and _cacheable(result):
                payload = json.dumps(result, allow_nan=False, separators=(",", ":")).encode("ascii")
                size = len(wire) + len(payload)
                if size <= self._max_bytes:
                    while len(self._cache) >= self._entries or self._bytes + size > self._max_bytes:
                        (old_wire, _), old_payload = self._cache.popitem(last=False)
                        self._bytes -= len(old_wire) + len(old_payload)
                    self._cache[key] = payload
                    self._bytes += size
            return result


def open_session(max_entries: int = 64, max_bytes: int = 16 * 1024 * 1024, *,
                 use_specialization: bool = False):
    """Pin a checked release snapshot. Set max_entries=0 to disable exact-input reuse.

    Each session serializes its calls. Reopen after deployment or dependency changes.
    Cache hits preserve the original solve diagnostics; time calls at the API boundary.
    Use caching only for models that depend solely on the submitted JSON and pinned runtime.
    """
    return _Session(max_entries, max_bytes, use_specialization)


def main():
    parser = argparse.ArgumentParser(description="Solve with the exported SCIP bundle; no LLM required")
    parser.add_argument("--params", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--time-limit", type=float, default=30)
    parser.add_argument("--specialized", action="store_true", help="Try the certified family solver")
    arguments = parser.parse_args()
    try:
        solver = solve_specialized if arguments.specialized else solve
        result = solver(_read_json(arguments.params), time_limit=arguments.time_limit)
        serialized = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if arguments.output:
            arguments.output.parent.mkdir(parents=True, exist_ok=True)
            arguments.output.write_text(serialized + "\n", encoding="utf-8")
        else:
            print(serialized)
        return 1 if result.get("status") == "error" else 0
    except Exception as exc:
        print("Input or bundle validation failed: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
