"""Render an offline review of the paired benchmarks and unmodified action sequences."""
import argparse
from collections import Counter
import json
from pathlib import Path

LABEL = {"milp":"直接 MILP", "raw":"联合输出", "resample":"冲突重采样"}
SPLITS = {"all":"全部实例", "test":"4–7 卡随机拓扑", "benchmark":"Mesh 与 DGX1", "stress":"8–9 卡非对称拓扑"}
REASONS = {"conflict":"动作冲突", "slot_limit":"时隙超限", "retry_limit":"重采样超限", "timelimit":"求解超时"}

STYLE = """
body{margin:auto;max-width:1060px;padding:32px 4%;background:#f4f7fa;color:#142d45;font:15px/1.7 system-ui,'Microsoft YaHei',sans-serif}
h1{margin:6px 0;font-size:clamp(23px,3vw,34px)}h2{font-size:19px;margin:26px 0 10px}small,p{color:#496478}
section,details{background:white;border:1px solid #d9e3eb;border-radius:10px;padding:14px 18px;overflow:auto;margin:8px 0}
summary{cursor:pointer}summary:hover,b,strong,a{color:#06736c}
table{border-collapse:collapse;width:100%;white-space:nowrap;font-variant-numeric:tabular-nums}
td,th{padding:8px;border-bottom:1px solid #e5ebf0;text-align:right}td:first-child,th:first-child{text-align:left}
th{font-size:13px;color:#45607a}i{height:6px;display:block;margin-top:3px;background:#dce5e9;border-radius:4px;min-width:90px}
i span{display:block;background:#12867f;height:100%;border-radius:4px}
.bad{color:#ac4220}code{display:inline-block;padding:1px 5px;margin:1px;background:#eef4f8;border-radius:4px}
nav a{display:inline-block;margin:5px 18px 6px 0}ol{padding-left:22px}
"""


def ratio(n, d):
    return f'{n}/{d} · {n/d:.1%}<i><span style="width:{100*n/d:.2f}%"></span></i>'


def comparison(split, results):
    table = [f'<h2 id="{split}">{SPLITS[split]}</h2><section><table>',
             '<tr><th>方法</th><th>可行 / 总数</th><th>最优 / 总数</th><th>可行耗时中位数</th><th>与 MILP 都完成</th><th>逐例加速中位数</th></tr>']
    for key, label in LABEL.items():
        x = results[key]
        speed = f'{x["paired_speedup"]:.2f}×' if x["paired"] and key!="milp" else "—"
        elapsed = f'{x["ms_feasible"]:.2f} ms' if x["feasible"] else "—"
        paired = x["paired"] if key != "milp" else "—"
        table.append(f'<tr><td>{label}</td><td>{ratio(x["feasible"], x["n"])}</td><td>{ratio(x["optimal"], x["n"])}</td><td>{elapsed}</td><td>{paired}</td><td>{speed}</td></tr>')
    table.append('</table>')
    for key in ("raw","resample"):
        x = results[key]
        if x["paired"]:
            table.append(f'<p>{LABEL[key]}与 MILP 共同完成的 {x["paired"]} 例中，模型耗时中位数为 <b>{x["paired_ms"]:.2f} ms</b>，MILP 为 {x["paired_milp_ms"]:.2f} ms。模型在 {x["faster"]} 例上更快。</p>')
    return "".join(table) + "</section>"


def describe(method, ref):
    if not method["feasible"]:
        name = method.get("failure") or method.get("status")
        return f'<span class="bad">{REASONS.get(name, "未完成")}</span>'
    if method["slots"] == ref:
        return f'<b>{ref} 时隙</b>'
    return f'{method["slots"]} 时隙'


def detail(row):
    title = f'{SPLITS[row["split"]]} #{row["id"]}　·　{row["spec"]["nodes"]} 卡 × {row["spec"]["chunks"]} 块　·　最短 {row["opt"]}'
    parts = [f'<details><summary>{title}　｜　直接 {describe(row["raw"],row["opt"])}　重采样 {describe(row["resample"],row["opt"])}</summary>']
    parts.append(f'<small>拓扑指纹 {row["graph"]}</small>')
    for key, label in LABEL.items():
        r = row[key]
        status = describe(r, row["opt"])
        extra = f'　·　冲突时隙 {r["conflict_slots"]}' if key != "milp" else ""
        parts.append(f'<details><summary>{label}　{status}　·　{r["ms"]:.2f} ms{extra}</summary>')
        if not r["feasible"]:
            parts.append('<p>本次未得到可行排程。仅展示失败之前已执行的动作。</p>')
        parts.append('<ol start="0">')
        for slot in r["schedule"] or []:
            sends = "".join(f'<code>{i}→{j} [{s},{c}]</code>' for s,i,j,c in slot)
            parts.append('<li>' + (sends or "等待") + '</li>')
        parts.append('</ol></details>')
    return "".join(parts) + "</details>"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=Path("v2/outputs_full"))
    root = p.parse_args().out
    data = json.loads((root / "comparison.json").read_text())
    rows = [json.loads(line) for line in (root / "cases.jsonl").read_text().splitlines()]
    seeds = json.loads((root / "seeds.json").read_text())
    stats = data["results"]
    settings = data["settings"]
    assert len(rows) == stats["all"]["raw"]["n"]
    page = [f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>联合动作与 MILP · TE-CCL V2</title><style>{STYLE}</style><main>
    <strong>TE-CCL　/　ALLGATHER　/　V2</strong>
    <h1>联合动作能否直接完成通信？</h1>
    <p>图 Transformer 编码持块状态与链路，DiT 用四步流匹配一次生成整个时隙的发送集合。直接输出遇到冲突即判失败。
    重采样只重新抽取发生冲突的接收端动作组，保留同一时隙的其他组。两种模式均无贪心排序或求解器修复。</p>
    <nav><a href="#all">整体结果</a><a href="#stress">压力测试</a><a href="#seeds">随机性</a><a href="#cases">逐例排程</a></nav>
    <section>主实验使用种子 {settings["seed"]}。分母含所有失败实例。最优表示达到已验证的最短完工时隙。直接 MILP 每个时域限定 {settings["seconds"]} 秒，超时计作该次未完成。
    <p>每种方法的耗时只统计各自成功生成的完整排程。加速倍数对双方均完成的实例逐个计算 MILP 耗时除以模型耗时，再取中位数。耗时包括从拓扑到排程的全部计算和重采样，排除加载、训练和事后核验。模型重复 {settings["repeats"]} 次取中位数。</p></section>"""]
    for split in SPLITS:
        page.append(comparison(split, stats[split]))
    page.append('<h2>失败原因</h2><section>')
    for key, label in LABEL.items():
        failures = Counter(r[key].get("failure") or r[key].get("status") for r in rows if not r[key]["feasible"])
        page.append('<p>' + label + '　' + ' / '.join(f'{REASONS[k]} {v} 例' for k,v in failures.items()) + '</p>')
    page.append('</section><h2 id="seeds">推理种子敏感性</h2><section><table><tr><th>策略</th><th>平均可行率</th><th>平均最优率</th><th>各次最优例数</th></tr>')
    for k, info in seeds.items():
        counts = " / ".join(str(h["optimal"]) for h in info["runs"])
        page.append(f'<tr><td>{LABEL[k]}</td><td>{info["feasible_rate"]:.2%}</td><td>{info["optimal_rate"]:.2%}</td><td>{counts}</td></tr>')
    page.append('</table><small>同一权重，种子顺序为 ' + "、".join(str(r["seed"]) for r in seeds["raw"]["runs"]) + '，各次独立评测。</small></section>')
    page.append('<h2 id="cases">逐例排程</h2><p>展开实例和方法查看各时隙。<code>i→j [s,c]</code> 表示 i 向 j 发送源节点 s 的第 c 块数据。编号从 0 开始。</p>')
    page.extend(detail(r) for r in rows)
    (root / "report.html").write_text("".join(page) + "</main></html>",encoding="utf-8")


if __name__ == "__main__":
    main()
