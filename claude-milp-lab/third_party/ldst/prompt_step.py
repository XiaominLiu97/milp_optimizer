# Copyright (c) 2026 Alibaba Group.
# SPDX-License-Identifier: MIT

import argparse
import json
import os
import re
import math
import tempfile
from typing import Dict, Any, List, Optional, Tuple

from utilities.logs import parse_scip_log
from utilities.est_time import predict_time
from utilities.scip_cli import get_default_params
from utilities.scip_cli import run_scip_script
from utilities.version_check import ensure_scip_version
from utilities.formulations import resolve_formulation
from ldst.components.feature import extract_features
from ldst.components.prompt import build_prompt
from ldst.components.llm import call_model

EPS_DEFAULT = 1e-6
DELTA_DEFAULT = 1e-12


def _minimal_list() -> List[str]:
    return [
        "branching/scorefunc",
        "nodeselection/estimate/stdpriority",
        "nodeselection/dfs/stdpriority",
        "separating/maxroundsroot",
        "separating/maxcutsroot",
        "presolving/maxrounds",
        "presolving/abortfac",
        "heuristics/feaspump/freq",
        "heuristics/feaspump/maxlpiterquot",
    ]


def _curated_list() -> List[str]:
    params: List[str] = []
    params += [
        "branching/scorefunc",
        "branching/preferbinary",
        "branching/relpscost/minreliable",
        "branching/relpscost/maxreliable",
        "branching/relpscost/sbiterquot",
        "branching/relpscost/sbiterofs",
    ]
    params += [
        "nodeselection/estimate/stdpriority",
        "nodeselection/dfs/stdpriority",
        "nodeselection/bfs/stdpriority",
        "nodeselection/childsel",
    ]
    params += [
        "separating/maxrounds",
        "separating/maxroundsroot",
        "separating/maxcuts",
        "separating/maxcutsroot",
        "separating/gomory/freq",
        "separating/cmir/freq",
        "separating/flowcover/freq",
        "separating/clique/freq",
        "separating/knapsackcover/freq",
        "separating/oddcycle/freq",
    ]
    params += [
        "presolving/maxrounds",
        "presolving/maxrestarts",
        "presolving/abortfac",
    ]
    params += [
        "heuristics/feaspump/freq",
        "heuristics/feaspump/freqofs",
        "heuristics/feaspump/maxdepth",
        "heuristics/feaspump/maxlpiterquot",
        "heuristics/feaspump/maxlpiterofs",
        "heuristics/feaspump/beforecuts",
        "heuristics/rins/nodesofs",
        "heuristics/rins/nodesquot",
        "heuristics/rins/minnodes",
        "heuristics/rins/maxnodes",
        "heuristics/rins/nwaitingnodes",
        "heuristics/rins/minfixingrate",
        "heuristics/localbranching/neighborhoodsize",
        "heuristics/localbranching/nodesofs",
        "heuristics/localbranching/nodesquot",
        "heuristics/localbranching/lplimfac",
        "heuristics/rens/nodesofs",
        "heuristics/rens/nodesquot",
        "heuristics/rens/minnodes",
        "heuristics/rens/maxnodes",
        "heuristics/rens/minfixingrate",
        "heuristics/rens/startsol",
    ]
    return params


def _whitelist(arg: str) -> List[Dict[str, Any]]:
    arg = (arg or "curated").lower()
    if os.path.isfile(arg):
        try:
            import yaml  # optional
        except Exception as e:
            raise SystemExit(f"YAML whitelist requires PyYAML: {e}")
        with open(arg, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or []
        return data
    # Require typed whitelist (full validation). No silent fallback.
    from utilities.whitelist import get_typed_whitelist
    return get_typed_whitelist(arg)


def _sense(path: str) -> int:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            in_obsense = False
            for i, line in enumerate(f):
                s = line.strip().lower()
                if not s:
                    continue
                if s.startswith("minimize"):
                    return -1
                if s.startswith("maximize"):
                    return 1
                if s.startswith("objsense"):
                    in_obsense = True
                    continue
                if in_obsense:
                    if s.startswith("max"):
                        return 1
                    if s.startswith("min"):
                        return -1
                if i > 5000:
                    break
    except Exception:
        pass
    return -1


def _idx(cols, *keys):
    for i, c in enumerate(cols):
        if any(k in c for k in keys):
            return i
    return None


def _bounds_at_tau(data: dict, tau: float):
    info = data.get("info") or {}
    cols = [str(c).lower() for c in (data.get("columns") or [])]
    rows = data.get("rows") or []
    it, ipr, idu = _idx(cols, "time"), _idx(cols, "primal"), _idx(cols, "dual")
    pr = du = float("nan")
    if it is not None and ipr is not None and idu is not None:
        for r in rows:
            if len(r) <= max(it, ipr, idu):
                continue
            t = r[it]
            if not (isinstance(t, (int, float)) and math.isfinite(t) and t <= tau):
                continue
            pv, dv = r[ipr], r[idu]
            if isinstance(pv, (int, float)) and math.isfinite(pv):
                pr = pv
            if isinstance(dv, (int, float)) and math.isfinite(dv):
                du = dv
    if not math.isfinite(pr):
        pv = info.get("primal_bound")
        if isinstance(pv, (int, float)) and math.isfinite(pv):
            pr = pv
    if not math.isfinite(du):
        dv = info.get("dual_bound")
        if isinstance(dv, (int, float)) and math.isfinite(dv):
            du = dv
    return pr, du


def _final_bounds(data: dict):
    info = data.get("info") or {}
    pr = info.get("primal_bound")
    du = info.get("dual_bound")
    pr = pr if isinstance(pr, (int, float)) and math.isfinite(pr) else float("nan")
    du = du if isinstance(du, (int, float)) and math.isfinite(du) else float("nan")
    return pr, du


def _primal_dual_integral(data: dict):
    info = data.get("info") or {}
    v = info.get("primal_dual_integral")
    return v if isinstance(v, (int, float)) and math.isfinite(v) else float("nan")


def _parse_params(param_str: str) -> Dict[str, Any]:
    """Parse 'key=val' pairs from a string into a dict."""
    params: Dict[str, Any] = {}
    if not param_str:
        return params
    parts = re.split(r"[;,\n]+", param_str)
    for part in parts:
        s = part.strip()
        if not s or "=" not in s:
            continue
        key, val = s.split("=", 1)
        key = key.strip()
        v = val.strip().strip("\"'")
        if not key:
            continue
        lv = v.lower()
        if lv in ("true", "false"):
            params[key] = lv == "true"
            continue
        if lv in ("on", "off"):
            params[key] = lv == "on"
            continue
        if re.fullmatch(r"[+-]?\d+", v):
            try:
                params[key] = int(v)
                continue
            except Exception:
                pass
        try:
            params[key] = float(v)
            continue
        except Exception:
            params[key] = v
    return params


def _read_meta_from_log(path: str) -> Dict[str, Any]:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("### LDST_META "):
                    raw = line.split("### LDST_META ", 1)[1].strip()
                    try:
                        return json.loads(raw)
                    except Exception:
                        # Some loggers may hard-wrap long lines; try to stitch a few following lines.
                        buf = raw
                        for _ in range(5):
                            nxt = next(f, "")
                            if not nxt:
                                break
                            buf += nxt.strip()
                            try:
                                return json.loads(buf)
                            except Exception:
                                continue
                        break
    except Exception:
        pass
    return {}


def _read_params_from_log(path: str) -> str:
    if not path or not os.path.exists(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("=== PARAMETER_STRING ==="):
                    return line.split("=== PARAMETER_STRING ===", 1)[1].strip()
    except Exception:
        pass
    return ""


def _split_list(val: str) -> List[str]:
    if not val:
        return []
    parts = [p.strip() for p in val.split(",")]
    return [p for p in parts if p]


def _agg_diag(diags: Optional[List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    if not diags:
        return None
    n = len(diags)

    def _stats(nums: List[float]) -> Dict[str, float]:
        nums = sorted(nums)
        if not nums:
            return {"mean": float("nan"), "median": float("nan"), "q25": float("nan"), "q75": float("nan")}
        m = sum(nums) / len(nums)
        med = nums[len(nums) // 2] if len(nums) % 2 == 1 else 0.5 * (nums[len(nums) // 2 - 1] + nums[len(nums) // 2])
        q25 = nums[int(0.25 * (len(nums) - 1))]
        q75 = nums[int(0.75 * (len(nums) - 1))]
        return {"mean": m, "median": med, "q25": q25, "q75": q75}

    keys = set()
    for d in diags:
        if isinstance(d, dict):
            keys.update(d.keys())

    agg: Dict[str, Any] = {}
    for k in sorted(keys):
        vals = []
        meaning = None
        for d in diags:
            dv = d.get(k)
            if isinstance(dv, list) and len(dv) >= 2:
                meaning = dv[1]
            dv = dv[0] if isinstance(dv, list) and dv else dv
            vals.append(dv)
        if k == "status":
            norm = [str(x).lower() for x in vals if x is not None]
            agg_val = norm[0] if norm and all(s == norm[0] for s in norm) else "mixed"
        else:
            nums = [float(x) for x in vals if isinstance(x, (int, float)) and math.isfinite(float(x))]
            if n <= 1 or len(nums) <= 1:
                agg_val = nums[0] if nums else float("nan")
            else:
                agg_val = _stats(nums)
        agg[k] = [agg_val, meaning] if meaning else agg_val
    return agg


def _load_response(resp: str) -> Optional[Dict[str, Any]]:
    if not resp:
        return None
    if os.path.isfile(resp):
        with open(resp, "r", encoding="utf-8") as f:
            text = f.read()
    else:
        text = resp
    return json.loads(text)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        af, bf = float(a), float(b)
        if not (math.isfinite(af) and math.isfinite(bf)):
            return False
        return abs(af - bf) <= 1e-9 * max(1.0, abs(bf))
    return a == b


def _format_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(int(v)) if isinstance(v, int) or (isinstance(v, float) and v.is_integer()) else str(v)
    return str(v)


def _edits_to_params(edits: List[Dict[str, Any]], best_cfg: Dict[int, Any],
                     idx_by_name: Dict[str, int], defaults: Dict[int, Any]) -> Dict[str, Any]:
    name_by_idx = {i: n for n, i in idx_by_name.items()}
    new_cfg = dict(best_cfg)
    for e in edits or []:
        idx = e.get("index")
        if isinstance(idx, str) and idx.isdigit():
            idx = int(idx)
        if not isinstance(idx, int):
            continue
        val = e.get("value")
        if isinstance(val, str):
            lv = val.strip().lower()
            if lv in ("true", "false"):
                val = lv == "true"
            else:
                try:
                    if re.fullmatch(r"[+-]?\d+", val.strip()):
                        val = int(val)
                    else:
                        val = float(val)
                except Exception:
                    pass
        new_cfg[idx] = val
    # Sparse vs defaults
    sparse = {i: v for i, v in new_cfg.items() if not _same(v, defaults.get(i))}
    out = {}
    for i in sorted(sparse):
        name = name_by_idx.get(i)
        if name:
            out[name] = sparse[i]
    return out


def _canon(cfg: Dict[int, Any], idxs: List[int]):
    return tuple((i, _format_value(cfg.get(i))) for i in idxs if i in cfg)


def _canon_cfg(cfg: Optional[Dict[int, Any]], defaults: Optional[Dict[int, Any]], idxs: List[int]):
    cfg = cfg or {}
    defaults = defaults or {}
    return _canon(_sparse(cfg, defaults), idxs)


def _sparse(cfg: Dict[int, Any], defaults: Dict[int, Any]) -> Dict[int, Any]:
    if not defaults:
        return cfg
    return {k: v for k, v in cfg.items() if not _same(v, defaults.get(k))}


def _domain_ok(val: Any, dom: Optional[Dict[str, Any]]) -> bool:
    """Domain check aligned with LDST. If dom missing, allow."""
    if not dom or "type" not in dom:
        return True
    t = dom.get("type")
    if t == "int":
        if isinstance(val, bool):
            return False
        if isinstance(val, float) and not val.is_integer():
            return False
        try:
            v = int(val)
        except Exception:
            return False
        lo, hi = int(dom.get("lower")), int(dom.get("upper"))
        return lo <= v <= hi
    if t == "float":
        if isinstance(val, bool):
            return False
        try:
            v = float(val)
        except Exception:
            return False
        lo, hi = float(dom.get("lower")), float(dom.get("upper"))
        return math.isfinite(v) and lo <= v <= hi
    if t == "bool":
        return isinstance(val, bool) and val in (dom.get("choices") or [False, True])
    if t == "cat":
        return val in (dom.get("choices") or [])
    return True


def _dom_desc(dom: Optional[Dict[str, Any]]) -> str:
    if not dom:
        return ""
    t = dom.get("type")
    if t == "bool":
        return "(bool)"
    if t == "cat":
        choices = dom.get("choices") or []
        if len(choices) > 5:
            choices = list(choices[:5]) + ["..."]
        return "(cat{" + ",".join(map(str, choices)) + "})"
    if t in ("int", "float"):
        lo = dom.get("lower", "")
        hi = dom.get("upper", "")
        return f"({t}[{lo},{hi}])"
    return f"({t})" if t else ""


def _filter_edits(edits, doms, max_edits, name_by_idx, base_cfg=None, defaults=None, archive=None, idxs=None):
    kept, dropped, params, fb = [], [], None, None
    hardcoded_bool = {"branching/preferbinary", "heuristics/feaspump/beforecuts"}
    for e in edits:
        if not isinstance(e, dict):
            continue
        val = e.get("value")
        wname = e.get("whitelist")
        idx = e.get("index")
        if isinstance(idx, str) and idx.isdigit():
            idx = int(idx)
        if not isinstance(idx, int) or idx not in name_by_idx:
            dropped.append(f"idx:{idx}")
            continue
        if wname is not None:
            w = str(wname).strip().lower().replace(" ", "")
            exp = name_by_idx[idx]
            last = exp.split("/")[-1].lower()
            if last not in w:
                dropped.append(f"mismatch:{idx}/{wname}")
                continue
        name = name_by_idx[idx]
        dom = doms.get(name) if doms else None
        # Coerce common 0/1 representations for bools to True/False (double-safe).
        # Also treat hardcoded bool params as bool even if domain is missing.
        is_bool = (dom and dom.get("type") == "bool") or (name in hardcoded_bool)
        if is_bool:
            if isinstance(val, str):
                lv = val.strip().lower()
                if lv in ("true", "false"):
                    val = True if lv == "true" else False
                elif lv in ("1", "0"):
                    val = True if lv == "1" else False
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                if int(val) in (0, 1) and float(val).is_integer():
                    val = True if int(val) == 1 else False
        if not _domain_ok(val, dom):
            dropped.append(f"dom:{idx}{_dom_desc(dom)}")
            continue
        t = (dom or {}).get("type")
        if t == "int":
            try:
                val = int(val)
            except Exception:
                pass
        elif t == "float":
            try:
                val = float(val)
            except Exception:
                pass
        if base_cfg is not None and idx in base_cfg and _same(val, base_cfg.get(idx)):
            dropped.append(f"same_base:{idx}")
            continue
        kept.append((idx, val))
    if len(kept) > max_edits:
        dropped.append(f"trunc:{len(kept)-max_edits}")
        kept = kept[:max_edits]
    if not kept:
        fb = f"invalid/empty edits; dropped={dropped}" if dropped else "no usable edits"
        return None, kept, dropped, fb
    base_cfg = base_cfg or {}
    defaults = defaults or {}
    params = _sparse({**base_cfg, **{i: v for i, v in kept}}, defaults)
    if archive is not None and idxs is not None:
        canon_params = _canon_cfg(params, defaults, idxs)
        canon_archive = {_canon_cfg(a.get("cfg"), defaults, idxs) for a in archive}
        if canon_params in canon_archive:
            fb = "non-novel config; try different indices/values"
            return None, kept, dropped, fb
    return params, kept, dropped, fb


def validate_llm_response(
    response: Optional[Dict[str, Any]],
    *,
    doms: Dict[str, Dict[str, Any]],
    max_edits: int,
    name_by_idx: Dict[int, str],
    base_cfg: Optional[Dict[int, Any]] = None,
    defaults: Optional[Dict[int, Any]] = None,
    archive: Optional[List[Dict[str, Any]]] = None,
    validate_with_scip: bool = True,
) -> Tuple[Optional[Dict[int, Any]], Dict[str, Any]]:
    """
    Validate LLM output into a solver-ready sparse param map (idx -> value).

    Validation layers:
    1) response schema sanity (dict + list edits)
    2) domain/type/index checks via whitelist
    3) dedup/novelty checks against archive
    4) SCIP semantic check (optional): can SCIP load generated .set
    """
    report: Dict[str, Any] = {"kept": [], "dropped": [], "feedback": None}
    if not isinstance(response, dict):
        report["feedback"] = "invalid response type; expected object"
        return None, report

    edits = response.get("edits")
    if edits is None:
        report["feedback"] = "invalid response schema; missing 'edits'"
        return None, report
    if not isinstance(edits, list):
        report["feedback"] = "invalid response schema; 'edits' must be a list"
        return None, report

    params_idx, kept, dropped, fb = _filter_edits(
        edits,
        doms,
        max_edits,
        name_by_idx,
        base_cfg=base_cfg or {},
        defaults=defaults or {},
        archive=archive or [],
        idxs=sorted(name_by_idx.keys()),
    )
    report["kept"] = kept
    report["dropped"] = dropped
    report["feedback"] = fb

    if params_idx is not None and not fb and validate_with_scip:
        ok, err = _validate_params_with_scip(params_idx, name_by_idx)
        if not ok:
            params_idx = None
            report["feedback"] = f"SCIP validation failed: {err}"

    return params_idx, report


def _validate_params_with_scip(params: Dict[int, Any], name_by_idx: Dict[int, str]) -> Tuple[bool, str]:
    """Validate candidate params by loading a .set file in SCIP. Returns (ok, error_msg)."""
    lines = []
    for idx in sorted(params.keys()):
        name = name_by_idx.get(idx)
        if not name:
            continue
        lines.append(f"{name} = {_format_value(params[idx])}")
    if not lines:
        return True, ""
    with tempfile.NamedTemporaryFile("w", suffix=".set", delete=False) as tf:
        for line in lines:
            tf.write(line + "\n")
        tf.flush()
        set_path = tf.name
    rc, out = run_scip_script([f"set load {set_path}", "quit"])
    try:
        os.remove(set_path)
    except Exception:
        pass
    if rc != 0 or ("ERROR" in (out or "")):
        # Extract first error line for feedback.
        msg = ""
        for line in (out or "").splitlines():
            if "ERROR" in line:
                msg = line.strip()
                break
        if not msg:
            msg = (out or "").strip().splitlines()[-1] if out else "SCIP rejected parameters"
        return False, msg
    return True, ""


def _load_history(path: str) -> List[Dict[str, Any]]:
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            # Normalize cfg keys back to ints (JSON stores dict keys as strings).
            cfg = rec.get("cfg")
            if isinstance(cfg, dict):
                norm = {}
                for k, v in cfg.items():
                    try:
                        ik = int(k)
                    except Exception:
                        ik = k
                    norm[ik] = v
                rec["cfg"] = norm
            out.append(rec)
    return out


def _save_history(path: str, archive: List[Dict[str, Any]]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for r in archive:
            f.write(json.dumps(r, ensure_ascii=True) + "\n")


def _load_base(path: str) -> Dict[str, Any]:
    if not path or not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_base(path: str, base: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(base, f, ensure_ascii=True)


def _params_to_cfg(params: Dict[str, Any], idx_by_name: Dict[str, int]) -> Dict[int, Any]:
    cfg: Dict[int, Any] = {}
    for name, val in params.items():
        if name not in idx_by_name:
            continue
        cfg[idx_by_name[name]] = val
    return cfg


def _compute_base(case: str, tau: float, base_data: dict) -> float:
    if case == "1":
        return float(predict_time(base_data, trunc_time=tau))
    if case == "2":
        return float(_primal_dual_integral(base_data))
    pr0, du0 = _final_bounds(base_data) if case == "3" else _bounds_at_tau(base_data, tau)
    return float(du0)


def _compute_loss(case: str, tau: float, base: float, sense: int, data: dict) -> float:
    if case == "1":
        pt = predict_time(data, trunc_time=tau)
        if not isinstance(pt, (int, float)) or not math.isfinite(pt):
            return float("inf")
        if not isinstance(base, (int, float)) or not math.isfinite(base) or base <= 0:
            return float("inf")
        val = float(pt) / base
        return max(val, DELTA_DEFAULT)
    if case == "2":
        pdi = _primal_dual_integral(data)
        if not isinstance(pdi, (int, float)) or not math.isfinite(pdi):
            return float("inf")
        if not isinstance(base, (int, float)) or not math.isfinite(base) or base <= 0:
            return float("inf")
        val = float(pdi) / base
        return max(val, DELTA_DEFAULT)
    pr, du = _final_bounds(data) if case == "3" else _bounds_at_tau(data, tau)
    if not isinstance(du, (int, float)) or not math.isfinite(du):
        return float("inf")
    if not isinstance(base, (int, float)) or not math.isfinite(base):
        return float("inf")
    val = 1.0 + sense * (du - base) / (abs(base) + EPS_DEFAULT)
    return max(val, DELTA_DEFAULT)


def main() -> int:
    ap = argparse.ArgumentParser(description="Build LDST prompt from logs and history (offline LLM step).")
    ap.add_argument("--instance", required=True, help="Instance path(s), comma-separated for multi-instance")
    ap.add_argument("--log", required=True, help="SCIP log path(s), comma-separated for multi-instance")
    ap.add_argument("--params", default="", help="Param string key=val;key=val for latest run")
    ap.add_argument("--case", choices=["1", "2", "3"], default=None, help="Case label (default: from log meta)")
    ap.add_argument("--tau", type=float, default=None, help="Time limit used in the run (default: from log meta)")
    ap.add_argument("--whitelist", default=None, help="Whitelist name or yaml path (default: from log meta)")
    ap.add_argument("--history", default=None, help="History JSONL path (default: <instance>.history.jsonl)")
    ap.add_argument("--trial", type=int, default=None, help="Trial number (default: auto)")
    ap.add_argument("--instance_count", type=int, default=None, help="(deprecated) Instance count for run context")
    ap.add_argument("--base_log", default=None, help="Default-run log path for baseline")
    ap.add_argument("--base", type=float, default=None, help="Override baseline value directly")
    ap.add_argument("--max_edits", type=int, default=20, help="Edit cap for prompt")
    ap.add_argument("--out_prompt", default=None, help="Optional output path to save prompt text")
    ap.add_argument("--response", default=None, help="LLM response JSON (file path or raw JSON)")
    ap.add_argument("--model", default="gpt-5.2", help="LLM model name")
    # LLM credentials and endpoints are read only from the environment
    # (OPENAI_API_KEY, optional OPENAI_BASE_URL); see README.md.
    ap.add_argument("--requery_cap", type=int, default=3, help="LLM requery cap if invalid response")
    ap.add_argument("--no_llm", action="store_true", help="Do not call LLM; only print prompt")
    ap.add_argument("--prompt_mode", choices=["ldst", "outcome_only", "static_context", "index_only"], default="ldst",
                    help="Prompt variant to construct (default: ldst)")
    ap.add_argument("--formulation", choices=["none", "auto"], default="auto",
                    help="Include the built-in problem-family formulation in the prompt (default: auto)")
    ap.add_argument("--formulation_tex", default=None,
                    help="Deprecated and ignored; formulations are built into utilities/formulations.py")
    ap.add_argument("--formulation_max_chars", type=int, default=2000,
                    help="Max characters for formulation snippet (default: 2000)")
    args = ap.parse_args()

    # Require SCIP CLI for strict parameter validation.
    try:
        ensure_scip_version()
    except Exception as e:
        raise SystemExit(f"SCIP validation required but unavailable: {e}")

    inst_list = _split_list(args.instance)
    log_list = _split_list(args.log)
    if not inst_list:
        raise SystemExit("No instances provided.")
    if not log_list:
        raise SystemExit("No logs provided.")
    if len(inst_list) != len(log_list):
        raise SystemExit("Instance/log count mismatch. Provide the same number of instances and logs.")
    metas = [_read_meta_from_log(p) for p in log_list]
    param_lines = [_read_params_from_log(p) for p in log_list]
    meta = metas[0] if metas else {}
    if not args.params and meta.get("params"):
        args.params = meta.get("params") or ""
    if not args.params and param_lines and param_lines[0]:
        args.params = param_lines[0]
    if args.case is None and meta.get("case"):
        args.case = str(meta.get("case"))
    if args.tau is None and meta.get("tau") is not None:
        try:
            args.tau = float(meta.get("tau"))
        except Exception:
            pass
    if args.whitelist is None and meta.get("whitelist"):
        args.whitelist = str(meta.get("whitelist"))
    if args.case is None or args.tau is None:
        raise SystemExit("Missing case/tau. Provide --case/--tau or include LDST_META in the log.")
    if not args.whitelist:
        args.whitelist = "minimal"
    if len(metas) > 1 or len(param_lines) > 1:
        for m in metas[1:]:
            if not m:
                continue
            if ("case" in m and str(m.get("case")) != str(args.case)) or ("tau" in m and float(m.get("tau")) != float(args.tau)):
                print("WARNING: log meta case/tau mismatch across logs; using the first log's values.")
                break
            if args.whitelist and "whitelist" in m and str(m.get("whitelist")) != str(args.whitelist):
                print("WARNING: log meta whitelist mismatch across logs; using the first log's value.")
                break
            if args.params and "params" in m and str(m.get("params")) != str(args.params):
                print("WARNING: log meta params mismatch across logs; using the first log's value.")
                break
        if args.params and len(param_lines) > 1:
            for p in param_lines[1:]:
                if p and p != args.params:
                    print("WARNING: log PARAMETER_STRING mismatch across logs; using the first log's value.")
                    break

    wl = _whitelist(args.whitelist)
    names = [w["name"] for w in wl]
    idx_by_name = {n: i + 1 for i, n in enumerate(names)}
    name_by_idx = {i: n for n, i in idx_by_name.items()}
    doms = {w["name"]: w for w in wl if isinstance(w, dict)}

    try:
        all_defaults = get_default_params()
        defaults = {idx_by_name[n]: all_defaults.get(n) for n in names}
    except Exception:
        defaults = {}

    inst_name = os.path.basename(inst_list[0])
    if inst_name.endswith(".mps.gz"):
        inst_name = inst_name[:-7]
    elif inst_name.endswith(".mps"):
        inst_name = inst_name[:-4]
    else:
        inst_name = os.path.splitext(inst_name)[0]
    if len(inst_list) > 1:
        inst_name = f"{inst_name}_multi_{len(inst_list)}"
    if not args.history:
        # Default history lives alongside the first log file for easier bookkeeping.
        log_dir = os.path.dirname(os.path.abspath(log_list[0])) if log_list else os.getcwd()
        args.history = os.path.join(log_dir, f"{inst_name}.history.jsonl")

    history_dir = os.path.dirname(os.path.abspath(args.history)) if args.history else os.getcwd()
    base_meta_path = os.path.join(history_dir, f"{inst_name}.base.jsonl")
    legacy_base_path = args.history + ".base.json"
    if os.path.exists(legacy_base_path) and not os.path.exists(base_meta_path):
        try:
            os.replace(legacy_base_path, base_meta_path)
        except Exception:
            pass

    archive = _load_history(args.history)
    trial = args.trial
    if trial is None and meta.get("trial") is not None:
        try:
            trial = int(meta.get("trial"))
        except Exception:
            trial = None
    if trial is None and len(metas) > 1:
        trials = [m.get("trial") for m in metas if m.get("trial") is not None]
        if trials:
            try:
                trial = int(trials[0])
            except Exception:
                trial = None
            if any(str(t) != str(trials[0]) for t in trials):
                raise SystemExit("Trial mismatch across logs. Ensure all logs correspond to the same trial.")
    if trial is None:
        raise SystemExit("Missing trial id. Provide --trial or include trial in LDST_META.")
    if int(trial) == 0:
        if archive or (args.history and os.path.exists(args.history)) or os.path.exists(base_meta_path) or os.path.exists(legacy_base_path):
            print(f"WARNING: trial 0 detected; clearing history/base files for a fresh start.")
        archive = []
        for p in (args.history, base_meta_path, legacy_base_path):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
    else:
        if not archive:
            raise SystemExit(f"History missing or empty for trial {trial}. Provide the correct --history or ensure prior trials were recorded.")

    # Auto-detect default run.
    meta_default = bool(meta.get("is_default")) if isinstance(meta, dict) else False
    params_empty = not (args.params or "").strip()
    is_default = meta_default or (not archive and params_empty)

    base_meta = _load_base(base_meta_path)

    bases = base_meta.get("bases") if isinstance(base_meta, dict) else None
    senses = base_meta.get("senses") if isinstance(base_meta, dict) else None
    if not isinstance(bases, dict) and isinstance(base_meta, dict) and "base" in base_meta:
        bases = {base_meta.get("instance"): base_meta.get("base")}
        senses = {base_meta.get("instance"): base_meta.get("sense")}
    if not isinstance(bases, dict):
        bases = {}
    if not isinstance(senses, dict):
        senses = {}

    base_val = args.base
    if base_val is None:
        if is_default:
            bases = {}
            senses = {}
            for inst, logp in zip(inst_list, log_list):
                base_data = parse_scip_log(logp)
                bases[inst] = _compute_base(args.case, args.tau, base_data)
                senses[inst] = _sense(inst)
            base_meta = {
                "bases": bases,
                "case": args.case,
                "tau": args.tau,
                "senses": senses,
                "instances": inst_list,
            }
            _save_base(base_meta_path, base_meta)
        elif args.base_log:
            base_logs = _split_list(args.base_log)
            if len(base_logs) != len(inst_list):
                raise SystemExit("base_log count mismatch with instances.")
            bases = {}
            for inst, logp in zip(inst_list, base_logs):
                base_data = parse_scip_log(logp)
                bases[inst] = _compute_base(args.case, args.tau, base_data)
            base_meta = {"bases": bases, "case": args.case, "tau": args.tau, "instances": inst_list}
        elif bases:
            pass
        else:
            raise SystemExit("Missing baseline. Provide --base_log or run trial 0 first.")
    else:
        bases = {inst: float(base_val) for inst in inst_list}
        for inst in inst_list:
            senses.setdefault(inst, _sense(inst))

    if args.case in ("2", "3"):
        for inst in inst_list:
            bv = bases.get(inst)
            if not (isinstance(bv, (int, float)) and math.isfinite(bv)):
                bases[inst] = 1e12

    sense_default = _sense(inst_list[0])

    instance_count = len(inst_list)
    if args.instance_count is not None and args.instance_count != instance_count:
        print(f"WARNING: --instance_count={args.instance_count} ignored (actual count={instance_count}).")

    params = _parse_params(args.params)
    cfg = _params_to_cfg(params, idx_by_name)

    loss_terms = []
    per_instances: List[Dict[str, Any]] = []
    for inst, logp in zip(inst_list, log_list):
        data = parse_scip_log(logp)
        base_i = bases.get(inst)
        sense_i = senses.get(inst, sense_default)
        loss_i = 1.0 if is_default else _compute_loss(args.case, args.tau, base_i, sense_i, data)
        if not (isinstance(loss_i, (int, float)) and math.isfinite(loss_i)):
            loss_terms = []
            break
        li = float(loss_i)
        if li <= 0 or not math.isfinite(li):
            li = DELTA_DEFAULT
        loss_terms.append(li)
        try:
            diag_i = extract_features(logp)
        except Exception:
            diag_i = {}
        per_instances.append({
            "instance": os.path.basename(inst),
            "loss": float(loss_i) if isinstance(loss_i, (int, float)) and math.isfinite(loss_i) else float("inf"),
            "diag": diag_i,
        })
    if is_default:
        loss = 1.0
    elif loss_terms:
        loss = math.exp(sum(math.log(max(li, DELTA_DEFAULT)) for li in loss_terms) / len(loss_terms))
    else:
        loss = float("inf")
    diag = per_instances[0]["diag"] if len(per_instances) == 1 else per_instances

    dup_feedback = None
    duplicate_current = False
    if archive:
        idxs_all = sorted(name_by_idx.keys())
        current_canon = _canon_cfg(cfg, defaults, idxs_all)
        for prev_trial in archive:
            prev_canon = _canon_cfg(prev_trial.get("cfg"), defaults, idxs_all)
            if current_canon == prev_canon:
                duplicate_current = True
                dup_feedback = (
                    f"current run duplicates trial {prev_trial.get('trial')}; ignore this run and propose a different config"
                )
                print(f"WARNING: Current trial {trial} has duplicate cfg as trial {prev_trial.get('trial')}")
                print("         Skipping history append and re-querying the LLM for a new configuration.")
                break

    if not duplicate_current:
        archive.append({"trial": int(trial), "cfg": cfg, "loss": float(loss), "diag": diag})
        archive = sorted(archive, key=lambda r: r["trial"])
        _save_history(args.history, archive)

    best = min(archive, key=lambda r: (r["loss"], -r["trial"]))
    best_loss = float(best["loss"])
    best_cfg = dict(best["cfg"])

    # inst_name already computed above

    formulation_text = resolve_formulation(
        inst_list, mode=args.formulation, tex_path=args.formulation_tex, max_chars=args.formulation_max_chars
    )

    resp = None
    params_idx = None
    kept = dropped = []
    fb = dup_feedback
    usage_sum = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    usage_seen = False
    for attempt in range(1, max(1, int(args.requery_cap)) + 1):
        prompt = build_prompt(
            best_loss,
            max_edits=args.max_edits,
            whitelist=wl,
            incumbent_cfg=best_cfg,
            archive=archive,
            idx_by_name=idx_by_name,
            defaults=defaults,
            top_b=3,
            recent_r=3,
            dedup=20,
            guidance=None,
            feedback=fb,
            case=args.case,
            prompt_mode=args.prompt_mode,
            run_context=f"{instance_count} instance{'s' if instance_count != 1 else ''} "
                       f"({'multi-instance' if instance_count != 1 else 'single-instance'}); "
                       f"loss = {'geometric mean of per-instance normalized loss' if instance_count != 1 else 'normalized single-instance loss'}; "
                       f"diagnostics: {'per-instance rows' if instance_count != 1 else 'raw per-run values'}",
            instance_name=inst_name,
            formulation_text=formulation_text,
        )

        if attempt == 1:
            if args.out_prompt:
                with open(args.out_prompt, "w", encoding="utf-8") as f:
                    f.write(prompt)
            else:
                print(prompt)

        if args.response:
            resp = _load_response(args.response) or {}
        elif args.no_llm:
            resp = None
        else:
            try:
                resp = call_model([{"role": "user", "content": prompt}], model=args.model)
            except Exception as e:
                print(f"LLM_ERROR: {e}")
                resp = None

        if resp is None:
            break
        meta_resp = resp.get("meta") or {}
        usage = meta_resp.get("_usage") if isinstance(meta_resp, dict) else None
        if isinstance(usage, dict):
            usage_seen = True
            for k in usage_sum:
                v = usage.get(k)
                if isinstance(v, (int, float)) and math.isfinite(v):
                    usage_sum[k] += int(v)
        params_idx, report = validate_llm_response(
            resp,
            doms=doms,
            max_edits=args.max_edits,
            name_by_idx=name_by_idx,
            base_cfg=best_cfg,
            defaults=defaults,
            archive=archive,
            validate_with_scip=True,
        )
        kept = report.get("kept") or []
        dropped = report.get("dropped") or []
        fb = report.get("feedback")
        if not fb:
            break
        if args.response:
            # If user provided response and it's invalid, do not requery.
            break

    if resp is not None:
        print("\n=== LLM_RESPONSE_JSON ===")
        print(json.dumps(resp, ensure_ascii=True))
        if kept or dropped:
            print(f"\nVALIDATION kept={kept} dropped={dropped}")
        if usage_seen:
            print(f"\nLLM_USAGE: input={usage_sum['input_tokens']} output={usage_sum['output_tokens']} total={usage_sum['total_tokens']}")

    total_runs = len(archive) * instance_count
    print(f"\nSOLVER_RUNS: method=ldst trials={len(archive)} instances={instance_count} total={total_runs}")

    if params_idx is None:
        print("\nVALIDATION_FAIL: no feasible novel config within requery cap")
        return 2
    if params_idx is not None:
        params_out = {}
        for i, v in params_idx.items():
            name = name_by_idx.get(i)
            if name:
                params_out[name] = v
        s = ",".join(f"{k}={_format_value(v)}" for k, v in params_out.items()) if params_out else ""
        print("\nNEXT_PARAMS: " + s)
    if trial is not None:
        try:
            print(f"NEXT_TRIAL: {int(trial) + 1}")
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
