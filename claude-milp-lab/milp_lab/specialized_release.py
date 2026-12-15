"""Read only the published benchmark summary. Never attach it to a Studio job."""
import json
import math
from pathlib import Path


def read_teccl_release(root):
    relative = Path("releases/teccl-mesh-v1")
    root = Path(root).resolve()
    path = root / relative / "benchmark.json"
    try:
        if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size > 250_000:
            return None
        with path.open("rb") as f:
            raw = f.read(250_001)
        if len(raw) > 250_000:
            return None
        r = json.loads(raw)
        rows = r["inputs"]
        if (not isinstance(rows, list) or len(rows) != 7 or r["family"]["all_verified"] is not True
                or r["cache"]["hits"] != 0 or r["cache"]["entries"] != 0 or
                r["cold_cli"]["comparable"] is not True or not all(x["checked"] is True for x in rows)):
            return None
        fast = [x for x in rows if x["backend"] == "teccl_mesh_exact"]
        fallback = [x for x in rows if x["backend"] == "SCIP" and x["epoch_multiplier"] == 2]
        if len(fast) != 6 or len(fallback) != 1:
            return None
        numbers = {"minimum": r["family"]["minimum"], "geomean": r["family"]["geomean"],
                   "cold_cli": r["cold_cli"]["speedup"], "fallback": fallback[0]["speedup"]}
        if not all(type(x) in (int, float) and math.isfinite(x) and 0 < x < 1e12 for x in numbers.values()):
            return None
        return {**numbers, "cases": len(fast), "bundle": (relative / "bundle").as_posix()}
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError, RuntimeError):
        return None
