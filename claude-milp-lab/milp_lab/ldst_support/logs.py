# Copyright (c) 2026 Alibaba Group.
# SPDX-License-Identifier: MIT

from pathlib import Path
import re


def parse_scip_log(log_input):
    if isinstance(log_input, (str, Path)):
        p = Path(log_input)
        text = p.read_text(encoding="utf-8", errors="ignore") if p.is_file() else str(log_input)
        lines = text.splitlines()
    else:
        lines = list(log_input)

    info, cols, rows = {}, [], []
    num_re = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
    suf_re = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))([kKmMgGtT])$")
    scale = {"k": 1e3, "m": 1e6, "g": 1e9, "t": 1e12}
    hdr_re = re.compile(r"^\s*time\s*\|\s*node\s*\|\s*left\s*\|", re.I)

    def _first_num(text: str):
        m = num_re.search(text or "")
        return float(m.group(0)) if m else None

    def _col_key(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", (s or "").strip().lower()).strip("_")

    def _parse_token(tok: str):
        t = (tok or "").strip()
        if not t or t in ("-", "--", "---"):
            return None
        t = t.replace(",", "")
        if t.endswith("%"):
            t = t[:-1].strip()
        lv = t.lower()
        if lv in ("inf", "+inf", "infinite", "infinity"):
            return float("inf")
        if lv in ("-inf", "-infinity"):
            return float("-inf")
        m = suf_re.fullmatch(t)
        if m:
            return float(m.group(1)) * scale[m.group(2).lower()]
        m = num_re.search(t)
        return float(m.group(0)) if m else None

    root = {}
    seps = {}
    heurs = {}
    cutselectors = {}
    lpstats = {}
    in_root = False
    in_table = None
    table_cols = []
    in_presolved = False
    in_bb_tree = False
    in_solution = False

    in_integrals = False
    for line in lines:
        if in_table and line and not line.startswith((" ", "\t")):
            in_table = None
        s = line.strip()
        if not s:
            if in_integrals:
                in_integrals = False
            continue
        sl = s.lower()

        if sl.startswith("presolved problem") and s.rstrip().endswith(":"):
            in_presolved = True
            continue
        if in_presolved:
            if not line.startswith((" ", "\t")):
                in_presolved = False
            else:
                if sl.startswith("variables"):
                    v = _first_num(s)
                    if v is not None:
                        info["presolved_vars"] = int(v)
                elif sl.startswith("constraints"):
                    nums = num_re.findall(s)
                    if nums:
                        info["presolved_cons_init"] = int(float(nums[0]))
                    if len(nums) > 1:
                        info["presolved_cons_max"] = int(float(nums[1]))
                continue

        if sl.startswith("b&b tree") and s.rstrip().endswith(":"):
            in_bb_tree = True
            continue
        if in_bb_tree:
            if not line.startswith((" ", "\t")):
                in_bb_tree = False
            else:
                m = re.match(r"^([^:]+):\s*(.*)$", s)
                if m:
                    key = _col_key(m.group(1))
                    val = m.group(2).strip()
                    num = _first_num(val)
                    if num is not None:
                        if key == "nodes_left":
                            info["bb_nodes_left"] = num
                        elif key == "max_depth":
                            info["bb_max_depth"] = num
                        elif key == "number_of_runs":
                            info["bb_num_runs"] = num
                continue

        if sl.startswith("solution") and s.rstrip().endswith(":"):
            in_solution = True
            continue
        if in_solution:
            if not line.startswith((" ", "\t")):
                in_solution = False
            else:
                if sl.startswith("solutions found"):
                    nums = num_re.findall(s)
                    if nums:
                        info["solutions_found"] = int(float(nums[0]))
                    if len(nums) > 1:
                        info["solutions_improvements"] = int(float(nums[1]))
                elif sl.startswith("first solution"):
                    pv = _first_num(s)
                    if pv is not None:
                        info["first_solution_primal"] = pv
                    m = re.search(r"after\s+[^,]*,\s*([0-9]+(?:\.\d+)?)\s*seconds", s, re.I)
                    if m:
                        info["first_solution_time"] = float(m.group(1))
                continue

        if sl.startswith("root node") and s.rstrip().endswith(":"):
            in_root = True
            continue
        if in_root:
            if not line.startswith((" ", "\t")):
                in_root = False
            else:
                m = re.match(r"^([^:]+):\s*(.*)$", s)
                if m:
                    key = _col_key(m.group(1))
                    val = m.group(2).strip()
                    num = _first_num(val)
                    if num is not None:
                        root[key] = num
                continue

        if re.match(r"^lp\b", sl) and ":" in s and ("iterations" in sl and "calls" in sl and "time" in sl):
            in_table = "lp"
            table_cols = [c for c in s.split(":", 1)[1].strip().split() if c.strip()]
            continue
        if sl.startswith("cutselectors") and ":" in s:
            in_table = "cutselectors"
            table_cols = [c for c in s.split(":", 1)[1].strip().split() if c.strip()]
            continue
        if sl.startswith("separators") and ":" in s:
            in_table = "separators"
            table_cols = [c for c in s.split(":", 1)[1].strip().split() if c.strip()]
            continue
        if sl.startswith("primal heuristics") and ":" in s:
            in_table = "heuristics"
            table_cols = [c for c in s.split(":", 1)[1].strip().split() if c.strip()]
            continue

        if in_table:
            if ":" not in s:
                continue
            name_part, rest = s.split(":", 1)
            name = name_part.strip()
            if not name:
                continue
            if name.startswith(">"):
                name = name.lstrip("> ").strip()
            rest = rest.split("(", 1)[0].rstrip()
            tokens = rest.split()
            if not tokens:
                continue
            entry = {}
            for i, col in enumerate(table_cols):
                if i >= len(tokens):
                    break
                entry[_col_key(col)] = _parse_token(tokens[i])
            if in_table == "separators":
                seps[_col_key(name)] = entry
            elif in_table == "heuristics":
                heurs[_col_key(name)] = entry
            elif in_table == "cutselectors":
                cutselectors[_col_key(name)] = entry
            elif in_table == "lp":
                lpstats[_col_key(name)] = entry
            continue

        if sl.startswith("integrals"):
            in_integrals = True
            continue
        if in_integrals and "primal-dual" in sl:
            nums = num_re.findall(s)
            if nums:
                info["primal_dual_integral"] = float(nums[0])
            if len(nums) > 1:
                info["primal_dual_integral_avg"] = float(nums[1])

        if sl.startswith("mps file:"):
            info["mps_file"] = s.split(":", 1)[1].strip(); continue
        if sl.startswith("time limit"):
            m = num_re.search(s)
            if m: info["time_limit"] = float(m.group(0))
            continue
        if sl.startswith("original problem has"):
            info["original_problem"] = s; continue
        if sl.startswith("presolved problem has"):
            info["presolved_problem"] = s; continue
        if sl.startswith("presolving time"):
            m = num_re.search(s)
            if m: info["presolving_time"] = float(m.group(0))
            continue
        if sl.startswith("scip status"):
            info["status"] = s.split(":", 1)[1].strip() if ":" in s else s; continue
        if sl.startswith("solving time"):
            m = num_re.search(s)
            if m: info["solving_time"] = float(m.group(0))
            continue
        if sl.startswith("solving nodes"):
            m = num_re.search(s)
            if m: info["solving_nodes"] = int(float(m.group(0)))
            continue
        if sl.startswith("primal bound"):
            m = num_re.search(s)
            if m: info["primal_bound"] = float(m.group(0))
            continue
        if sl.startswith("dual bound"):
            m = num_re.search(s)
            if m: info["dual_bound"] = float(m.group(0))
            continue
        if sl.startswith("gap"):
            m = num_re.search(s)
            if m: info["gap"] = float(m.group(0))
            continue
        if "optimal:" in sl or "infeasible:" in sl or "unbounded:" in sl:
            info["final_summary"] = s

        if not cols and hdr_re.match(line):
            cols = [c.strip() for c in line.split("|") if c.strip()]
            continue

        if cols and "|" in line:
            parts = [c.strip() for c in line.split("|")]
            if parts and parts[0] == "": parts = parts[1:]
            if parts and parts[-1] == "": parts = parts[:-1]
            if not parts:
                continue
            tm = re.match(r"^[^0-9]*([0-9]+(?:\.\d+)?)([a-zA-Z]+)?$", parts[0])
            if not tm:
                continue
            t = float(tm.group(1))
            unit = (tm.group(2) or "s").lower()
            if unit.startswith("ms"):
                t /= 1000.0
            elif unit.startswith("m"):
                t *= 60.0
            elif unit.startswith("h"):
                t *= 3600.0
            row = []
            for i, c in enumerate(parts):
                if i == 0:
                    row.append(t); continue
                v = c.strip()
                if v in ("", "-", "--", "---", "-----"):
                    row.append(float("nan")); continue
                v2 = v.replace(",", "")
                if v2.endswith("%"):
                    v2 = v2[:-1].strip()
                lv = v2.lower()
                if lv in ("unknown", "unkn", "nan", "na", "n/a"):
                    row.append(float("nan")); continue
                if lv in ("inf", "+inf", "infinite", "infinity"):
                    row.append(float("inf")); continue
                if lv in ("-inf", "-infinity"):
                    row.append(float("-inf")); continue
                m = suf_re.fullmatch(v2)
                if m:
                    row.append(float(m.group(1)) * scale[m.group(2).lower()]); continue
                if num_re.fullmatch(v2):
                    row.append(float(v2)); continue
                row.append(float("nan"))
            if len(row) < len(cols):
                row += [float("nan")] * (len(cols) - len(row))
            rows.append(row[:len(cols)])

    if root:
        if "first_lp_value" in root:
            info["root_first_lp_value"] = root["first_lp_value"]
        if "first_lp_iters" in root:
            info["root_first_lp_iters"] = root["first_lp_iters"]
        if "first_lp_time" in root:
            info["root_first_lp_time"] = root["first_lp_time"]
        if "final_dual_bound" in root:
            info["root_final_dual_bound"] = root["final_dual_bound"]
        if "final_root_iters" in root:
            info["root_final_root_iters"] = root["final_root_iters"]
        if "root_lp_estimate" in root:
            info["root_lp_estimate"] = root["root_lp_estimate"]

    if seps:
        info["separators"] = seps
        sep_map = {
            "gomory": "cuts_gomory",
            "cmir": "cuts_cmir",
            "flowcover": "cuts_flowcover",
            "clique": "cuts_clique",
            "knapsackcover": "cuts_knapsackcover",
            "oddcycle": "cuts_oddcycle",
        }
        for name, key in sep_map.items():
            if name in seps:
                info[key] = seps[name].get("applied")
                info[f"sep_time_{name}"] = seps[name].get("exectime")

    if cutselectors:
        total_sel = 0.0
        total_root = 0.0
        has_sel = False
        for _, entry in cutselectors.items():
            sel = entry.get("selected")
            rsel = entry.get("rootselec")
            if isinstance(sel, (int, float)):
                total_sel += sel
                has_sel = True
            if isinstance(rsel, (int, float)):
                total_root += rsel
                has_sel = True
        if has_sel:
            info["cuts_selected_total"] = total_sel
            info["cuts_selected_root"] = total_root

    if lpstats:
        sb = lpstats.get("strong_branching")
        if sb:
            info["sb_time"] = sb.get("time")
            info["sb_calls"] = sb.get("calls")
            info["sb_iters"] = sb.get("iterations")
        sb_root = lpstats.get("at_root_node")
        if sb_root:
            info["sb_root_calls"] = sb_root.get("calls")
            info["sb_root_iters"] = sb_root.get("iterations")

    if heurs:
        info["heuristics"] = heurs
        for name in ("feaspump", "rins", "localbranching", "rens"):
            h = heurs.get(name)
            if not h:
                continue
            info[f"heur_{name}_calls"] = h.get("calls")
            info[f"heur_{name}_time"] = h.get("exectime")
            info[f"heur_{name}_found"] = h.get("found")
            info[f"heur_{name}_best"] = h.get("best")

    return {"info": info, "columns": cols, "rows": rows}


if __name__ == "__main__":
    import json, sys

    if len(sys.argv) < 2:
        raise SystemExit("usage: python3 logs.py <file_or_folder>")
    p = Path(sys.argv[1])
    if p.is_dir():
        for f in sorted(p.iterdir()):
            if f.is_file() and f.suffix == ".out":
                print(json.dumps({"file": str(f), **parse_scip_log(f)}, ensure_ascii=True))
    elif p.is_file():
        print(json.dumps(parse_scip_log(p), ensure_ascii=True))
    else:
        raise SystemExit(f"not found: {p}")
