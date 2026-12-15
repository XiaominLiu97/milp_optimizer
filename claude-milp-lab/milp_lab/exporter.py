"""Build a self-contained production solver, independent of agents and credentials."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
import platform
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path


MODEL_FILES = ("model.py", "mapping.py", "solver.py", "settings.json", "domain.json")
_MESH_RELEASE = {
    "model.py": "22b2e936936e04057b919dbec4cf8895363572ef6c498cff5497f6d87659a4d4",
    "mapping.py": "0a8ed60e3900e96d7fb309299a3d5176b617f5c7bfd5a44fd28787f6c5e94f0b",
    "domain.json": "a36904a4fb97f47d822c0fea7b2375364b8a31abe515f29727b4c2bd1045605d",
    "settings.json": "ca3d163bab055381827226140568f3bef7eaac187cebd76878e0b63e9e442356",
}


def _is_certified_mesh_release(directory):
    # The analytic solver returns both the candidate and original solution under
    # original variable names. Keep independent candidates on their normal path.
    if (directory / "solver.py").exists():
        return False
    for name, digest in _MESH_RELEASE.items():
        path = directory / name
        if not path.is_file() or hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != digest:
            return False
    return True

SOLVE_SOURCE = Path(__file__).with_name("production_entry.py").read_text(encoding="utf-8").replace(
    "_EXPECTED_MESH_FILES = {}", "_EXPECTED_MESH_FILES = " + repr(_MESH_RELEASE), 1)


def _copy_model(source: Path, target: Path) -> None:
    source = Path(source)
    if source.is_symlink() or not source.is_dir():
        raise ValueError(f"Model source must be a real directory: {source}")
    source = source.resolve()
    target.mkdir()
    for name in MODEL_FILES:
        path = source / name
        if path.is_symlink():
            raise ValueError(f"Symlink not allowed in a solver bundle: {path}")
        if not path.exists():
            if name == "model.py":
                raise ValueError(f"Missing model.py: {source}")
            continue
        if not path.is_file() or path.resolve().parent != source:
            raise ValueError(f"Invalid model file: {path}")
        if path.suffix == ".py":
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        shutil.copyfile(path, target / name)


def _safe_metadata(metadata: dict) -> dict:
    # Metadata must be an explicit, serializable audit record, never a config/env dump.
    forbidden = ("api_key", "auth_token", "access_token", "password", "secret")

    def inspect(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if any(marker in str(key).lower() for marker in forbidden):
                    raise ValueError("Do not include credentials in export metadata")
                inspect(child)
        elif isinstance(value, list):
            for child in value:
                inspect(child)

    inspect(metadata)
    return json.loads(json.dumps(metadata, allow_nan=False))


def _production_policy(metadata: dict) -> dict:
    config = metadata.get("config", {})
    if not isinstance(config, dict):
        raise ValueError("Export metadata config must be an object")
    gap = config.get("gap_limit", 0)
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or not math.isfinite(gap) or gap < 0:
        raise ValueError("gap_limit must be a finite nonnegative number")
    seeds = config.get("seeds", [0])
    if not isinstance(seeds, list) or not seeds:
        raise ValueError("seeds must be a nonempty list of SCIP random seeds")
    if any(isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2147483647
           for seed in seeds):
        raise ValueError("seeds must be integers between 0 and 2147483647")
    return {"gap_limit": float(gap), "seed": seeds[0],
            "seed_policy": "first configured benchmark seed; deterministic production default"}


def _runtime_snapshot() -> tuple[dict, str]:
    versions, requirements, unpinned = {}, [], []
    for package, fallback in (("pyscipopt", ">=5.7,<7"), ("jsonschema", ">=4.20,<5")):
        try:
            version = importlib.metadata.version(package)
            versions[package] = version
            requirements.append(f"{package}=={version}")
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
            unpinned.append(package)
            requirements.append(package + fallback)
    scip_version = None
    model = None
    try:
        from pyscipopt import Model
        model = Model()
        scip_version = ".".join(str(value) for value in (
            model.getMajorVersion(), model.getMinorVersion(), model.getTechVersion()))
    except (ImportError, OSError, AttributeError):
        # An export may be inspected on a host without a loadable SCIP native library.
        # Do not imply its native runtime was verified on that host.
        pass
    finally:
        if model is not None:
            model.freeProb()
    return {"python": platform.python_version(), "platform": platform.platform(),
            "packages": versions, "scip": scip_version, "unpinned_packages": unpinned}, "\n".join(requirements) + "\n"


def export_bundle(candidate_dir: Path, reference_dir: Path,
                  destination: Path, metadata: dict) -> Path:
    """Export after the caller's benchmark gate; never silently overwrite a release.

    This function does not certify mathematical equivalence. The manifest records
    the caller-supplied evidence and explicitly labels its empirical scope.
    """
    from jsonschema.validators import validator_for

    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Release already exists: {destination}")
    metadata = _safe_metadata(metadata)
    policy = _production_policy(metadata)
    runtime, requirements = _runtime_snapshot()
    domain_path = Path(reference_dir) / "domain.json"
    if domain_path.is_symlink() or not domain_path.is_file():
        raise ValueError("The immutable reference needs a regular domain.json")
    domain = json.loads(domain_path.read_text(encoding="utf-8"))
    validator_for(domain).check_schema(domain)
    worker_path = Path(__file__).with_name("worker.py")
    if not worker_path.is_file() or worker_path.is_symlink():
        raise ValueError("Standalone runtime worker.py is missing")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.build-", dir=destination.parent))
    try:
        _copy_model(candidate_dir, staging / "candidate")
        _copy_model(reference_dir, staging / "reference")
        specialization = None
        if all(_is_certified_mesh_release(staging / role) for role in ("candidate", "reference")):
            specialization = "teccl_mesh_exact.py"
            shutil.copyfile(Path(__file__).with_name(specialization), staging / specialization)
        shutil.copyfile(worker_path, staging / "runtime_worker.py")
        (staging / "solve.py").write_text(SOLVE_SOURCE, encoding="utf-8")
        (staging / "policy.json").write_text(
            json.dumps(policy, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        (staging / "requirements.txt").write_text(requirements, encoding="utf-8")
        (staging / "README.md").write_text(
            "# 专用 SCIP 求解包\n\n"
            "安装：`python -m pip install -r requirements.txt`。\n\n"
            "运行：`python solve.py --params params.json --output result.json --time-limit 30`。\n\n"
            "Python：`from solve import solve; result = solve(params, time_limit=30)`。\n\n"
            "默认 solve 始终调用 SCIP。使用 solve_specialized(params) 或 CLI --specialized 可以启用"
            "导出时匹配到的专用算法。支持的参数范围由算法证书限定，其他输入自动交回 SCIP。\n\n"
            "对于常驻服务，可以使用下列方式开启已校验的求解包快照。\n\n"
            "```python\nfrom solve import open_session\n"
            "with open_session(use_specialization=True, max_entries=0) as session:\n"
            "    result = session.solve(params, time_limit=30)\n```\n\n"
            "max_entries=0 关闭解复用，适合测量新输入。改为正整数可以复用相同输入及时间限制的最优解。"
            "默认最多 64 项及 16 MiB 的序列化输入与输出。只对仅依赖输入和固定运行环境的模型启用复用。"
            "命中时返回首次求解的诊断信息和独立副本，实际调用耗时应在外层测量。session.cache_info()"
            " 可查看命中、未命中、占用项数与字节数。部署新包后重新创建 session。\n\n"
            "本包运行不需要 Claude Code、gateway 或 API key。输入使用原模型的 domain.json 校验，"
            "可行解映射回原模型后由 SCIP 检查。SCIP 时间限制之外另有进程超时。\n\n"
            "policy.json 保留离线配置的 gap_limit，并使用 seeds 列表的第一个种子作为生产默认值；"
            "未提供配置时为 gap=0、seed=0。solve(params, time_limit=30) 仅覆盖时间限制。\n\n"
            "requirements.txt 固定导出环境中已安装的 PySCIPOpt/jsonschema 版本；manifest.json "
            "记录 Python、包和原生 SCIP 版本。若依赖未安装，unpinned_packages 会标记未固定项，"
            "必须在完整环境重新验证和导出。\n\n"
            "manifest.json 记录导出元数据和文件 SHA-256，用于检测意外文件修改；它不是签名。"
            "实验通过不等于对整个参数域的数学等价证明。只运行可信模型和插件代码；"
            "子进程不是操作系统安全沙箱。生产前请在目标平台复测，固定依赖版本。\n",
            encoding="utf-8")
        hashes = {
            path.relative_to(staging).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(staging.rglob("*")) if path.is_file()
        }
        manifest = {
            "format_version": 1,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "verification_scope": "empirical checks; not a parameter-domain equivalence certificate",
            "metadata": metadata,
            "production_policy": policy,
            "specialization_module": specialization,
            "runtime": runtime,
            "sha256": hashes,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"Release already exists: {destination}")
        staging.rename(destination)
        return destination
    finally:
        # Only this invocation's freshly-created staging directory is removed.
        if staging.exists() and staging.parent.resolve() == destination.parent.resolve():
            shutil.rmtree(staging)
