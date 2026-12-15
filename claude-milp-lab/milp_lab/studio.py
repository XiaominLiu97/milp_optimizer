"""Local Agent Team Studio API and background experiment manager.

The server binds only 127.0.0.1. It does not accept credentials through the UI:
live jobs inherit credentials configured in the launcher's environment.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import threading
from urllib.parse import unquote, urlsplit
import uuid

from .agents import ROLE_INSTRUCTIONS, find_claude, redact
from .orchestrator import DEFAULTS, load_project, validate_config
from .storage import read_json, write_json

JOB_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_BODY = 1_000_000
ACTIVE = {"queued", "running"}
MAX_AGENTS = 500
AGENT_DETAIL_BUDGET = 4_000_000


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_payload(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [safe_payload(item) for item in value]
    if isinstance(value, dict):
        return {key: safe_payload(item) for key, item in value.items()}
    return value


def reject_secrets(value, path=()):
    """Reject credential fields before settings reach persistent storage."""
    if isinstance(value, dict):
        for key, item in value.items():
            if path == ("claude",) and key == "max_output_tokens":
                if type(item) is not int or item <= 0:
                    raise ValueError("claude.max_output_tokens must be a positive integer")
                continue
            normalized = re.sub(r"[^a-z]", "", str(key).lower())
            if any(word in normalized for word in ("apikey", "token", "secret", "password", "credential", "authorization")):
                raise ValueError("Configure credentials through environment variables, not Studio config")
            reject_secrets(item, (*path, key))
    elif isinstance(value, list):
        for item in value:
            reject_secrets(item, path)


def validate_studio_config(supplied):
    if not isinstance(supplied, dict):
        raise ValueError("config must be an object")
    reject_secrets(supplied)
    # validate_config also constructs ClaudeBackend to check its fields; this
    # performs no credential preflight, subprocess launch, or remote API call.
    return deepcopy(validate_config(supplied))


def read_tail(path: Path, maximum=65_536) -> str:
    if not path.is_file() or path.is_symlink():
        return ""
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - maximum))
        return handle.read(maximum).decode("utf-8", errors="replace")


def failure_summary(events, agents):
    """Describe the recorded agent failure without guessing the upstream cause."""
    if not events or events[-1].get("kind") not in {"agent_failed", "round_failed"}:
        return None
    terminal = events[-1]
    failed_index = next((index for index in range(len(events) - 1, -1, -1)
                         if events[index].get("kind") == "agent_failed"), None)
    if failed_index is None:
        return None
    failed = events[failed_index]
    if terminal.get("kind") == "round_failed":
        # The controller records a failed diagnostic before closing its round.
        # Do not reclassify an earlier handled proposer error as terminal.
        round_id = terminal.get("round_id")
        if (type(round_id) is not int or failed.get("name") != f"r{round_id}-diagnostic"
                or terminal.get("error") != failed.get("message")):
            return None
    identity = (failed.get("node_id"), failed.get("name"))
    started = next((event for event in reversed(events[:failed_index])
                    if event.get("kind") == "agent_started"
                    and (event.get("node_id"), event.get("name")) == identity), {})
    workspace = str(started.get("workspace", "")).replace("\\", "/")
    agent = next((item for item in agents if workspace.endswith("/" + item["id"])), {})
    call = agent.get("call_status") if isinstance(agent.get("call_status"), dict) else {}
    invocation = agent.get("invocation") if isinstance(agent.get("invocation"), dict) else {}
    role = started.get("role") or invocation.get("role")
    if terminal.get("kind") == "round_failed" and role != "diagnostic":
        return None
    message = str(failed.get("message", ""))
    kind = "agent_error"
    if call.get("timed_out") is True or call.get("error_type") == "AgentTimeoutError":
        kind = "agent_timeout"
    elif "interrupted or exceeded" in message:
        kind = "agent_interrupted_or_timeout"  # Legacy logs cannot distinguish these.
    return {"kind": kind, "agent": failed.get("name"), "node_id": failed.get("node_id"),
            "role": role,
            "model": started.get("model") or call.get("model") or invocation.get("model"),
            "message": message, "timestamp": failed.get("timestamp"),
            "timeout_seconds": call.get("timeout_seconds"), "elapsed_seconds": call.get("elapsed_seconds"),
            "error_type": call.get("error_type"), "source": "agent_failed"}


def baseline_summary(run):
    """Count only recorded measurements, never infer progress from elapsed time."""
    splits = {}
    for split in ("train", "validation"):
        path = run / "measurements" / f"baseline-{split}.json"
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 10_000_000:
            continue
        try:
            path.resolve().relative_to(run.resolve())
            rows = read_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
            continue
        splits[split] = {"count": len(rows), "valid_count": sum(
            not row.get("error") and not row.get("verification_errors") and row.get("status") not in {None, "error"}
            for row in rows)}
    if not splits:
        return None
    state = "completed" if len(splits) == 2 else "partial"
    if any(value["count"] != value["valid_count"] for value in splits.values()):
        state = "failed"
    return {"state": state, "splits": splits}


def linux_descendants(root_pid: int) -> dict[int, tuple[int, str]]:
    """Find children across process groups/sessions via the kernel parent table."""
    table = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            fields = stat[stat.rfind(")") + 2:].split()
            table[int(entry.name)] = (int(fields[1]), fields[19])
        except (OSError, ValueError, IndexError):
            continue
    result = {}
    frontier = {root_pid}
    while frontier:
        children = {pid for pid, (parent, _) in table.items()
                    if parent in frontier and pid not in result and pid != root_pid}
        result.update({pid: table[pid] for pid in children})
        frontier = children
    return result


def _same_linux_process(pid: int, start_time: str) -> bool:
    try:
        stat = (Path("/proc") / str(pid) / "stat").read_text()
        return stat[stat.rfind(")") + 2:].split()[19] == start_time
    except (OSError, IndexError):
        return False


def terminate_process_tree(process) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=15, check=False)
        if process.poll() is None:
            process.kill()
        return
    if sys.platform.startswith("linux"):
        # Freeze before enumerating so independent worker sessions cannot keep
        # spawning descendants while the tree is being terminated.
        captured = {}
        try:
            os.kill(process.pid, signal.SIGSTOP)
            for _ in range(8):
                current = linux_descendants(process.pid)
                new = set(current) - set(captured)
                captured.update(current)
                for pid in new:
                    if pid != os.getpid() and _same_linux_process(pid, captured[pid][1]):
                        try:
                            os.kill(pid, signal.SIGSTOP)
                        except ProcessLookupError:
                            pass
                if not new:
                    break
            for pid, (_, start_time) in reversed(list(captured.items())):
                if pid != os.getpid() and _same_linux_process(pid, start_time):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        finally:
            try:
                process.kill()
            except ProcessLookupError:
                pass
    else:
        # macOS does not expose /proc; ps traverses PPIDs across sessions.
        try:
            output = subprocess.check_output(["ps", "-axo", "pid=,ppid="], text=True)
            table = dict(tuple(map(int, line.split())) for line in output.splitlines())
            targets, frontier = [], {process.pid}
            while frontier:
                children = {pid for pid, parent in table.items() if parent in frontier and pid not in targets}
                targets.extend(children)
                frontier = children
            for pid in reversed(targets):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        finally:
            process.kill()


class Studio:
    def __init__(self, root: Path):
        from .team import default_team, validate_team

        self.root = Path(root).resolve(strict=True)
        self.web = Path(__file__).with_name("web").resolve()
        self.directory = self.within(self.root / ".studio")
        self.jobs_dir = self.within(self.directory / "jobs")
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.processes = {}
        self.jobs = {}
        self.closed = False
        self.revision = 0
        self.team = default_team()
        saved = self.directory / "team.json"
        if saved.is_file():
            try:
                record = read_json(saved)
                self.team = validate_team(record["team"])
                self.revision = int(record.get("revision", 0))
            except (ValueError, KeyError, TypeError):
                pass
        self.config = deepcopy(DEFAULTS)
        if (self.directory / "config.json").is_file():
            try:
                self.config = validate_studio_config(read_json(self.directory / "config.json"))
            except (ValueError, TypeError):
                pass
        self.config.setdefault("claude", {}).setdefault("model", "milp-agent")
        self.selected_project = ""
        selection = self.directory / "project.json"
        if selection.is_file() and not selection.is_symlink() and selection.stat().st_size <= 4096:
            try:
                record = read_json(selection)
                if isinstance(record, dict) and set(record) == {"project"}:
                    self.selected_project = str(self.project(record["project"]))
            except (ValueError, TypeError, OSError):
                pass
        self._recover_jobs()

    def within(self, value: Path, *, must_exist=False) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self.root / path
        path = path.resolve(strict=must_exist)
        try:
            path.relative_to(self.root)
        except ValueError:
            raise ValueError("Path must remain inside the Studio workspace") from None
        return path

    def project(self, value) -> Path:
        if not isinstance(value, str) or not value:
            raise ValueError("Choose a model project inside this workspace")
        path = self.within(Path(value), must_exist=True)
        if not path.is_dir():
            raise ValueError("Model project must be a directory")
        for name in ("model.py", "domain.json", "instances.json"):
            component = path / name
            if component.is_symlink() or not component.is_file():
                raise ValueError(f"Model project requires a regular {name} file")
            self.within(component, must_exist=True)
        return path

    def projects(self) -> list:
        results = []
        examples = self.root / "examples"
        if examples.is_dir():
            for path in sorted(examples.iterdir()):
                if path.is_dir():
                    try:
                        project = self.project(str(path))
                        results.append({"label": path.name, "path": str(project),
                                        "demo_available": self.demo_available(project)})
                    except (ValueError, OSError):
                        pass
        return results

    def demo_available(self, project: Path) -> bool:
        project = Path(project).resolve()
        for path in (project / "demo_candidate" / "model.py", project / "demo_candidate.py"):
            try:
                if path.is_file() and not path.is_symlink():
                    self.within(path, must_exist=True).relative_to(project)
                    return True
            except (ValueError, OSError):
                pass
        return False

    def current_project(self, projects=None) -> str:
        if self.selected_project:
            try:
                return str(self.project(self.selected_project))
            except (ValueError, OSError):
                self.selected_project = ""
        projects = self.projects() if projects is None else projects
        for preferred in ("teccl_allgather", "allgather"):
            match = next((item for item in projects if item["label"] == preferred), None)
            if match:
                return match["path"]
        return projects[0]["path"] if projects else ""

    def select_project(self, value):
        project = self.project(value)
        with self.lock:
            target = self.directory / "project.json"
            if target.is_symlink():
                raise ValueError("Saved project selection cannot be a symlink")
            temporary = self.within(self.directory / f"project-{uuid.uuid4().hex}.tmp")
            try:
                with temporary.open("x", encoding="utf-8") as handle:
                    json.dump({"project": project.relative_to(self.root).as_posix()}, handle, ensure_ascii=False)
                    handle.write("\n")
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            self.selected_project = str(project)
            return {"project": self.selected_project}

    def models(self) -> list[str]:
        # This profile contains public model identifiers, not credentials. Expose
        # only the validated models array; never return arbitrary profile fields.
        profile = self.root / ".local" / "gateway-profile.json"
        try:
            if profile.is_symlink() or not profile.is_file() or profile.stat().st_size > MAX_BODY:
                return ["milp-agent"]
            self.within(profile, must_exist=True)
            record = read_json(profile)
            items = record.get("models", []) if isinstance(record, dict) else []
            if not isinstance(items, list):
                return ["milp-agent"]
            result = []
            for model in items[:256]:
                if (isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", model)
                        and model not in result):
                    result.append(model)
            return result or ["milp-agent"]
        except (ValueError, OSError, TypeError):
            return ["milp-agent"]

    def _job_dir(self, job_id: str) -> Path:
        if not JOB_ID.fullmatch(job_id):
            raise ValueError("Invalid run identifier")
        return self.within(self.jobs_dir / job_id)

    def _save_job(self, job):
        # Credentials are never part of this record. Avoid partial writes while
        # another tab reads the same record or after a process crash.
        path = self._job_dir(job["id"]) / "job.json"
        temporary = path.with_suffix(".tmp")
        write_json(temporary, safe_payload(job))
        temporary.replace(path)

    def _recover_jobs(self):
        for directory in self.jobs_dir.iterdir():
            if not JOB_ID.fullmatch(directory.name) or directory.is_symlink():
                continue
            record = directory / "job.json"
            if not record.is_file() or record.is_symlink() or record.stat().st_size > MAX_BODY:
                continue
            try:
                job = read_json(record)
                if job.get("id") != directory.name:
                    continue
                job["output_dir"] = str(directory / "output")
                job["run_dir"] = None
                if job.get("status") in ACTIVE:
                    job.update(status="failed", finished_at=now(), error="Studio restarted; previous job state is stale and was not resumed")
                    self._save_job(job)
                self.jobs[job["id"]] = job
            except (OSError, ValueError, TypeError, AttributeError):
                continue

    def state(self):
        from .team import CONTEXT_KEYS
        from .specialized_release import read_teccl_release

        projects = self.projects()
        with self.lock:
            return {"team": deepcopy(self.team), "revision": self.revision,
                    "config": deepcopy(self.config), "project": self.current_project(projects),
                    "projects": projects, "runs": self.list_jobs(), "token": self.token,
                    "models": self.models(), "teccl_release": read_teccl_release(self.root),
                    "roles": ROLE_INSTRUCTIONS, "context_keys": CONTEXT_KEYS,
                    "readiness": {"claude_available": bool(find_claude(self.config.get("claude", {}).get("executable"))),
                                  "credential_configured": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))}}

    def save_team(self, team):
        from .team import validate_team

        team = validate_team(team)
        with self.lock:
            self.revision += 1
            self.team = deepcopy(team)
            write_json(self.directory / "team.json", {"team": self.team, "revision": self.revision})
            return {"team": deepcopy(self.team), "revision": self.revision}

    def save_config(self, supplied):
        config = validate_studio_config(supplied)
        with self.lock:
            if self.closed:
                raise ValueError("Studio is shutting down")
            path = self.directory / "config.json"
            temporary = path.with_suffix(".tmp")
            write_json(temporary, config)
            temporary.replace(path)
            self.config = deepcopy(config)
            return {"config": safe_payload(deepcopy(config))}

    def preview(self, payload):
        from .team import preview_node, validate_team

        team = validate_team(payload["team"])
        project = self.project(payload["project"])
        config = validate_studio_config(payload.get("config", self.config))
        return preview_node(team, payload["node_id"], project, config=config)

    def start(self, payload):
        from .team import validate_team

        if not isinstance(payload, dict):
            raise ValueError("Run request must be a JSON object")
        mode = payload.get("mode", "demo")
        if mode not in {"demo", "live"}:
            raise ValueError("mode must be demo or live")
        project = self.project(payload["project"])
        if mode == "demo" and not self.demo_available(project):
            raise ValueError("当前项目没有 Demo 固定提案（demo_candidate/model.py 或 demo_candidate.py）；请选择 Live 使用 Claude Code，或为该项目提供 Demo 提案。")
        load_project(project)  # Validate domain/splits without executing the model.
        team = validate_team(payload["team"])
        requested_config = validate_studio_config(payload.get("config", self.config))
        config = deepcopy(requested_config)
        if mode == "live":
            if not find_claude(config["claude"].get("executable")):
                raise ValueError("Claude Code is not installed; configure its executable or use demo")
            if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
                raise ValueError("Live mode requires gateway credentials in the Studio launch environment; no key is accepted by this UI")
        if mode == "demo":
            config["rounds"] = 1
        job_id = uuid.uuid4().hex
        with self.lock:
            if self.closed:
                raise ValueError("Studio is shutting down")
            if any(job["status"] in ACTIVE for job in self.jobs.values()):
                raise ValueError("A run is already active; finish or stop it before starting another benchmark")
            self.select_project(str(project))
            directory = self._job_dir(job_id)
            directory.mkdir()
            write_json(directory / "config.json", config)
            write_json(directory / "team.json", team)
            self.save_config(requested_config)
            job = {"id": job_id, "mode": mode, "status": "queued", "created_at": now(),
                   "started_at": None, "finished_at": None, "project": str(project),
                   "run_dir": None, "output_dir": str(directory / "output"),
                   "returncode": None, "error": None, "team_revision": self.revision,
                   "config": deepcopy(config), "rounds": {}}
            self.jobs[job_id] = job
            self._save_job(job)
            thread = threading.Thread(target=self._run, args=(job_id,), daemon=True, name=f"milp-run-{job_id[:8]}")
            thread.start()
            return safe_payload(deepcopy(job))

    def _command(self, job, directory):
        return [sys.executable, "-m", "milp_lab", "demo" if job["mode"] == "demo" else "optimize",
                "--project", job["project"], "--team", str(directory / "team.json"),
                "--config", str(directory / "config.json"), "--output", job["output_dir"]]

    def _run(self, job_id):
        directory = self._job_dir(job_id)
        process = None
        try:
            with (directory / "stdout.log").open("wb") as log:
                with self.lock:
                    job = self.jobs[job_id]
                    if job["status"] == "stopped" or self.closed:
                        return
                    environment = os.environ.copy()
                    environment["PYTHONIOENCODING"] = "utf-8"
                    environment["PYTHONUNBUFFERED"] = "1"
                    # Support a user-selected workspace when the package is not installed.
                    environment["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
                    options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
                    process = subprocess.Popen(self._command(job, directory), cwd=self.root, env=environment,
                                               stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **options)
                    self.processes[job_id] = process
                    job.update(status="running", started_at=now())
                    self._save_job(job)
                returncode = process.wait()
            with self.lock:
                job = self.jobs[job_id]
                job.update(returncode=returncode, finished_at=now())
                if job["status"] != "stopped":
                    job["status"] = "completed" if returncode == 0 else "failed"
                    if returncode:
                        job["error"] = f"Experiment process exited with code {returncode}; see logs"
                self._save_job(job)
        except Exception as exc:
            with self.lock:
                job = self.jobs[job_id]
                if job["status"] != "stopped":
                    job.update(status="failed", error=redact(str(exc)), finished_at=now())
                self._save_job(job)
        finally:
            with self.lock:
                self.processes.pop(job_id, None)

    def stop(self, job_id):
        self._job_dir(job_id)
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError("Run not found")
            job = self.jobs[job_id]
            if job["status"] not in ACTIVE:
                return deepcopy(job)
            job.update(status="stopped", finished_at=now())
            self._save_job(job)
            process = self.processes.get(job_id)
        if process is not None:
            terminate_process_tree(process)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
        return self.get_job(job_id)

    def _run_directory(self, job_id):
        output = self._job_dir(job_id) / "output"
        if not output.is_dir() or output.is_symlink():
            return None
        candidates = [directory for directory in output.iterdir() if directory.is_dir() and not directory.is_symlink()]
        return sorted(candidates)[-1] if candidates else None

    def _agent_directory(self, run):
        path = run / "workspaces"
        if not path.exists():
            path = run / "agents"  # Read pre-Studio experiment artifacts.
        if not path.is_dir() or path.is_symlink():
            return None
        try:
            path.resolve().relative_to(run.resolve())
        except ValueError:
            return None
        return path

    def _read_agent(self, path, agent_dir, *, detail_budget=None):
        """Read one confined invocation; polling can omit large detail fields."""
        if path.is_symlink() or (path / "context.json").is_symlink():
            raise ValueError("Invocation artifacts must be regular files")
        path.resolve().relative_to(agent_dir.resolve())
        name = str(path.relative_to(agent_dir)).replace("\\", "/")
        agent = {"id": name, "name": name, "details_omitted": []}
        used = 0
        for field in ("invocation", "call_status", "trace", "context", "transmitted_context", "response", "system_prompt"):
            artifact = path / ("system_prompt.txt" if field == "system_prompt" else f"{field}.json")
            if not artifact.is_file() or artifact.is_symlink():
                continue
            # Polling remains compact; a user-selected invocation can contain
            # several source copies plus multi-round feedback in its context.
            maximum = 1_000_000 if field == "trace" else (100_000 if field == "system_prompt" else (2_000_000 if detail_budget is None else 300_000))
            size = artifact.stat().st_size
            if size > maximum:
                agent["details_omitted"].append(field)
                continue
            # Always retain invocation/status metadata, including the failed
            # invocation, so error attribution never depends on detail budget.
            is_detail = field in {"context", "transmitted_context", "response", "system_prompt"}
            if is_detail and detail_budget is not None and used + size > detail_budget:
                agent["details_omitted"].append(field)
                continue
            try:
                agent[field] = artifact.read_text(encoding="utf-8") if field == "system_prompt" else read_json(artifact)
                if field == "trace" and detail_budget is not None:
                    agent[field] = {key: value for key, value in agent[field].items() if key != "events"}
                if is_detail:
                    used += size
            except (OSError, ValueError):
                pass
        return agent, used

    def get_agent(self, job_id, invocation_id):
        self._job_dir(job_id)
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError("Run not found")
        if (not isinstance(invocation_id, str) or not invocation_id or len(invocation_id) > 512
                or "\\" in invocation_id or invocation_id.startswith("/")
                or any(part in {"", ".", ".."} for part in invocation_id.split("/"))):
            raise ValueError("Invalid invocation identifier")
        run = self._run_directory(job_id)
        agent_dir = self._agent_directory(run) if run else None
        if agent_dir is None:
            raise KeyError("Invocation not found")
        path = agent_dir / invocation_id
        path.resolve().relative_to(agent_dir.resolve())
        if not (path / "context.json").is_file():
            raise KeyError("Invocation not found")
        agent, _ = self._read_agent(path, agent_dir)
        return safe_payload(agent)

    def get_job(self, job_id, *, detail=True):
        self._job_dir(job_id)
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError("Run not found")
            job = deepcopy(self.jobs[job_id])
        job["config"] = {}
        snapshot = self._job_dir(job_id) / "config.json"
        if snapshot.is_file() and not snapshot.is_symlink() and snapshot.stat().st_size < MAX_BODY:
            try:
                config = read_json(snapshot)
                if isinstance(config, dict):
                    job["config"] = config
            except (OSError, ValueError):
                pass
        job["rounds"] = {}
        run = self._run_directory(job_id)
        job["run_dir"] = str(run) if run else None
        if not detail:
            return safe_payload(job)
        job.update(logs=redact(read_tail(self._job_dir(job_id) / "stdout.log")), events=[],
                   release=None, history=[], artifacts=[], agents=[], failure=None, baseline=None, evolution=[],
                   agents_meta={"total": 0, "returned": 0, "limit": MAX_AGENTS, "truncated": False,
                                "details_omitted": 0, "detail_budget_bytes": AGENT_DETAIL_BUDGET})
        if run is None:
            return safe_payload(job)
        for line in read_tail(run / "events.jsonl", 262_144).splitlines():
            try:
                record = json.loads(line)
                if isinstance(record, dict):
                    job["events"].append(record)
            except ValueError:
                pass
        for field in ("release", "history", "rounds"):
            path = run / f"{field}.json"
            if path.is_file() and not path.is_symlink() and path.stat().st_size < 2_000_000:
                try:
                    value = read_json(path)
                    if field != "rounds" or isinstance(value, dict):
                        job[field] = value
                except (ValueError, OSError):
                    pass
        evolution_root = run / "evolution"
        evolution_bytes = 0
        if evolution_root.is_dir() and not evolution_root.is_symlink():
            for snapshot in sorted(evolution_root.glob("*/evolution.json"))[:60]:
                try:
                    if snapshot.is_symlink() or not snapshot.is_file():
                        continue
                    snapshot.resolve().relative_to(evolution_root.resolve())
                    size = snapshot.stat().st_size
                    if size > 2_000_000:
                        job["evolution"].append({"name": snapshot.parent.name, "status": "details_omitted",
                            "state": "details_omitted", "details_omitted": True, "artifact_path": str(snapshot),
                            "reason": "演化记录超过页面读取上限；完整记录保存在该文件中。"})
                        continue
                    value = read_json(snapshot)
                    if isinstance(value, dict):
                        # Per-instance evidence stays in the artifact. Polling shows
                        # bounded lineage/state instead of discarding large runs.
                        for event in value.get("events", []):
                            if isinstance(event, dict):
                                event.pop("measurements", None)
                        compact_size = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
                        if evolution_bytes + compact_size > 500_000:
                            job["evolution"].append({"name": snapshot.parent.name, "status": value.get("status"),
                                "state": value.get("state"), "details_omitted": True, "artifact_path": str(snapshot),
                                "reason": "页面演化记录总量达到上限；完整记录保存在该文件中。"})
                            continue
                        job["evolution"].append(value)
                        evolution_bytes += compact_size
                except (ValueError, OSError):
                    pass
        job["ldst"] = []
        for snapshot in sorted((run / "ldst").glob("*/ldst.json"))[:100]:
            try:
                if snapshot.is_symlink() or snapshot.stat().st_size > 2_000_000:
                    continue
                value = read_json(snapshot)
                for event in value.get("events", []):
                    event.pop("measurements", None)
                job["ldst"].append(value)
            except (ValueError, OSError, TypeError):
                pass
        for path in sorted(run.rglob("*")):
            if len(job["artifacts"]) >= 500:
                break
            if path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts:
                try:
                    path.resolve().relative_to(run.resolve())
                except ValueError:
                    continue
                job["artifacts"].append({"name": str(path.relative_to(run)).replace("\\", "/"), "path": str(path)})
        agent_dir = self._agent_directory(run)
        if agent_dir is not None:
            paths = sorted(agent_dir.rglob("context.json"))
            job["agents_meta"].update(total=len(paths), truncated=len(paths) > MAX_AGENTS)
            remaining = AGENT_DETAIL_BUDGET
            for context_path in paths[:MAX_AGENTS]:
                try:
                    agent, used = self._read_agent(context_path.parent, agent_dir, detail_budget=remaining)
                except (OSError, ValueError):
                    continue
                remaining -= used
                job["agents"].append(agent)
                if agent["details_omitted"]:
                    job["agents_meta"]["details_omitted"] += 1
            job["agents_meta"]["returned"] = len(job["agents"])
        job["baseline"] = baseline_summary(run)
        if job["status"] == "failed":
            job["failure"] = failure_summary(job["events"], job["agents"])
        return safe_payload(job)

    def list_jobs(self):
        with self.lock:
            identifiers = sorted(self.jobs, key=lambda key: self.jobs[key].get("created_at", ""), reverse=True)
        return [self.get_job(job_id, detail=False) for job_id in identifiers[:100]]

    def close(self):
        with self.lock:
            self.closed = True
            active = [key for key, job in self.jobs.items() if job["status"] in ACTIVE]
        for job_id in active:
            self.stop(job_id)


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_close(self):
        if hasattr(self, "studio"):
            self.studio.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server_version = "MILPStudio/0.1"

    def log_message(self, format, *args):
        # Never include request bodies, tokens, or query strings in access logs.
        return

    @property
    def studio(self):
        return self.server.studio

    def _host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _headers(self, status, content_type, length):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()

    def _json(self, value, status=200):
        body = json.dumps(safe_payload(value), ensure_ascii=False, allow_nan=False).encode("utf-8")
        try:
            self._headers(status, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)
        except ConnectionError:
            self.close_connection = True  # The polling tab may have closed mid-response.

    def _error(self, status, message):
        self._json({"error": redact(str(message))}, status)

    def _post_body(self):
        token = self.headers.get("X-Studio-Token", "")
        if not hmac.compare_digest(token, self.studio.token):
            raise PermissionError("Missing or invalid Studio token; refresh this page")
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            raise PermissionError("Cross-origin requests are not allowed")
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise ValueError("Content-Type must be application/json")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Invalid Content-Length") from None
        if not 0 < length <= MAX_BODY:
            raise ValueError("JSON request must be between 1 byte and 1 MB")
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Request must be a JSON object")
        return payload

    def do_GET(self):
        if not self._host_ok():
            self._error(403, "Only localhost requests are allowed")
            return
        path = unquote(urlsplit(self.path).path)
        try:
            if path == "/api/state":
                self._json(self.studio.state())
            elif path == "/api/runs":
                self._json({"runs": self.studio.list_jobs()})
            elif path.startswith("/api/runs/") and "/agents/" in path:
                job_id, invocation_id = path[len("/api/runs/"):].split("/agents/", 1)
                self._json(self.studio.get_agent(job_id, invocation_id))
            elif path.startswith("/api/runs/"):
                self._json(self.studio.get_job(path[len("/api/runs/"):]))
            elif path.startswith("/api/"):
                self._error(404, "API endpoint not found")
            else:
                relative = "index.html" if path == "/" else path.lstrip("/")
                requested = (self.studio.web / relative).resolve()
                try:
                    requested.relative_to(self.studio.web)
                except ValueError:
                    self._error(403, "Static path is outside the web directory")
                    return
                if not requested.is_file():
                    self._error(404, "File not found")
                    return
                content = requested.read_bytes()
                content_type = mimetypes.guess_type(requested.name)[0] or "application/octet-stream"
                if content_type.startswith("text/") or requested.suffix == ".js":
                    content_type += "; charset=utf-8"
                self._headers(200, content_type, len(content))
                self.wfile.write(content)
        except ConnectionError:
            self.close_connection = True
        except KeyError as exc:
            self._error(404, exc.args[0])
        except (ValueError, OSError, TypeError) as exc:
            self._error(400, exc)
        except Exception as exc:
            self._error(500, exc)

    def do_POST(self):
        if not self._host_ok():
            self._error(403, "Only localhost requests are allowed")
            return
        try:
            payload = self._post_body()
            path = unquote(urlsplit(self.path).path)
            if path == "/api/team":
                self._json(self.studio.save_team(payload["team"]))
            elif path == "/api/config":
                if set(payload) != {"config"}:
                    raise ValueError("Settings request accepts only config")
                self._json(self.studio.save_config(payload["config"]))
            elif path == "/api/project":
                if not isinstance(payload, dict) or set(payload) != {"project"}:
                    raise ValueError("Project selection accepts only a project path")
                self._json(self.studio.select_project(payload["project"]))
            elif path == "/api/preview":
                self._json(self.studio.preview(payload))
            elif path == "/api/runs":
                self._json(self.studio.start(payload), 202)
            elif path.startswith("/api/runs/") and path.endswith("/stop"):
                self._json(self.studio.stop(path[len("/api/runs/"):-len("/stop")]))
            else:
                self._error(404, "API endpoint not found")
        except ConnectionError:
            self.close_connection = True
        except PermissionError as exc:
            self._error(403, exc)
        except KeyError as exc:
            self._error(400, f"Missing field or run: {exc.args[0]}")
        except (ValueError, TypeError, OSError) as exc:
            self._error(400, exc)
        except Exception as exc:
            self._error(500, exc)


def make_server(root: Path, port: int = 8765) -> StudioServer:
    studio = Studio(root)
    server = StudioServer(("127.0.0.1", port), Handler)
    server.studio = studio
    return server


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Local Claude Code MILP Agent Team Studio")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    server = make_server(Path(args.root), args.port)
    print(f"Agent Team Studio: http://127.0.0.1:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
