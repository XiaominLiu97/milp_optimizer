"""Timeout-controlled SCIP execution with credentials removed from child env.

This prevents accidental credential inheritance; Python candidates are still
trusted local code and require OS/container isolation for hostile submissions.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from .worker import empty_result


def scrubbed_environment() -> dict[str, str]:
    sensitive_prefixes = ("ANTHROPIC_", "OPENAI_", "UPSTREAM_", "CLAUDE_", "MILP_GATEWAY_", "AWS_", "AZURE_", "GOOGLE_")
    sensitive_parts = ("API_KEY", "AUTH_TOKEN", "SECRET", "PASSWORD", "ACCESS_TOKEN", "PRIVATE_KEY")
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith(sensitive_prefixes)
                   and not any(part in key.upper() for part in sensitive_parts)}
    environment["OMP_NUM_THREADS"] = "1"
    environment["OPENBLAS_NUM_THREADS"] = "1"
    environment["MKL_NUM_THREADS"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONHASHSEED"] = "0"
    # The child is a fresh process: don't inherit unrelated module lookup paths.
    environment.pop("PYTHONPATH", None)
    return environment


def kill_process_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.kill()
    except ProcessLookupError:
        pass


def failure_result(message: str, wall_time: float, status="error") -> dict:
    result = empty_result()
    result.update(status=status, error=message, verification_errors=[message], wall_time=wall_time)
    return result


def wait_for_worker(process, timeout):
    # Windows already waits on a kernel handle. POSIX Popen.wait(timeout) in
    # Python 3.10 polls at up to 50 ms, obscuring short SCIP improvements.
    if os.name == "nt":
        return process.wait(timeout=timeout)
    finished = threading.Event()
    def reap():
        try:
            process.wait()
        finally:
            finished.set()
    waiter = threading.Thread(target=reap, daemon=True)
    waiter.start()
    if not finished.wait(timeout):
        raise subprocess.TimeoutExpired(process.args, timeout)
    return process.returncode


def run_instance(candidate_dir: Path, reference_dir: Path, params: dict, *,
                 time_limit: float, gap_limit: float = 0, seed: int = 0,
                 timeout_seconds: float | None = None, log_path: Path | None = None) -> dict:
    candidate_dir = Path(candidate_dir).resolve(strict=True)
    reference_dir = Path(reference_dir).resolve(strict=True)
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError("time_limit must be positive and finite")
    timeout_seconds = timeout_seconds if timeout_seconds is not None else time_limit + 30
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive and finite")
    request = {
        "operation": "solve", "candidate_dir": str(candidate_dir), "reference_dir": str(reference_dir),
        "params": params, "time_limit": time_limit, "gap_limit": gap_limit, "seed": seed,
    }
    worker_path = Path(__file__).with_name("worker.py").resolve()
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="milp-scip-") as temporary:
        scratch = Path(temporary)
        request_path, result_path = scratch / "request.json", scratch / "result.json"
        request.update(collect_ldst=True, scip_log_path=str(scratch / "scip.log"))
        request_path.write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        # Logs use a file rather than PIPE, so verbose candidates cannot fill RAM.
        with (scratch / "worker.log").open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, str(worker_path), str(request_path), str(result_path)],
                cwd=scratch, env=scrubbed_environment(), stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, **options,
            )
            try:
                wait_for_worker(process, timeout_seconds)
            except subprocess.TimeoutExpired:
                kill_process_tree(process)
                process.wait(timeout=10)
                return failure_result("SCIP worker exceeded its wall-clock timeout", time.perf_counter() - started, "timeout")
        if log_path is not None and (scratch / "scip.log").is_file():
            Path(log_path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(scratch / "scip.log", log_path)
        if process.returncode or not result_path.exists():
            with (scratch / "worker.log").open("rb") as log:
                log.seek(0, 2)
                log.seek(max(0, log.tell() - 4000))
                tail = log.read().decode("utf-8", errors="replace")
            return failure_result(f"SCIP worker failed ({process.returncode}): {tail}", time.perf_counter() - started)
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
            if not isinstance(result, dict) or "status" not in result or "feasible" not in result:
                raise ValueError("Missing worker result fields")
            json.dumps(result, allow_nan=False)
            result["process_wall_time"] = time.perf_counter() - started
            return result
        except (ValueError, TypeError) as exc:
            return failure_result(f"Malformed worker result: {exc}", time.perf_counter() - started)
