"""Self-contained offline results, including per-slot decisions."""
import argparse
import json
from pathlib import Path

from v2.report import STYLE, ratio, describe

METHODS = {"milp":"直接 MILP", "matching":"仅最大匹配", "flow":"硬约束 Flow Matching"}
GROUPS = {"all":"全部实例", "test":"4–7 卡随机拓扑", "benchmark":"Mesh 与 DGX1", "stress":"8–9 卡非对称拓扑"}


def comparison(x):
    parts = ["<section><table><tr><th>策略</th><th>可行</th><th>达到最短</th><th>可行解平均差距</th><th>完成排程中位耗时</th></tr>"]
    for key, label in METHODS.items():
        s = x[key]
        gap = f'{s["gap_feasible"]:.2%}' if s["feasible"] else '—'
        ms = f'{s["ms_feasible"]:.2f} ms' if s["feasible"] else '—'
        parts.append(f'<tr><td>{label}</td><td>{ratio(s["feasible"],s["n"])}</td><td>{ratio(s["optimal"],s["n"])}</td><td>{gap}</td><td>{ms}</td></tr>')
    parts.append("</table>")
    f, d = x["flow"], x["flow_vs_matching"]
    if f["paired"]:
        parts.append(f"""<p>双方均完成的 {f['paired']} 例中，MILP 与模型耗时中位数分别为
            {f['paired_milp_ms']:.2f} ms 和 {f['paired_ms']:.2f} ms。
            模型在 {f['faster']} 例更快，逐例加速中位数 <b>{f['paired_speedup']:.2f}×</b>。</p>""")
    parts.append(f"<small>与等权最大匹配相比，加入模型后有 {d['wins']} 例时隙数减少、{d['ties']} 例持平、{d['losses']} 例增加。</small></section>")
    return "".join(parts)


def case(r):
    spec = r["spec"]
    title = f'{GROUPS[r["split"]]} #{r["id"]}　·　{spec["nodes"]} 卡 × {spec["chunks"]} 块　·　最短 {r["opt"]}'
    parts = [f'<details><summary>{title}　｜　模型 {describe(r["flow"],r["opt"])}　MILP {describe(r["milp"],r["opt"])}</summary>']
    for key, label in METHODS.items():
        method = r[key]
        if not method["feasible"]:
            parts.append(f'<p>{label} 超时。本次耗时 {method["ms"]:.2f} ms。</p>')
            continue
        parts.append(f'<details><summary>{label}　{describe(method,r["opt"])}　·　{method["ms"]:.2f} ms</summary><ol start="0">')
        for slot in method["schedule"]:
            sends = "".join(f'<code>{i}→{j} [{s},{c}]</code>' for s,i,j,c in slot)
            parts.append('<li>' + (sends or "等待到达") + '</li>')
        parts.append("</ol></details>")
    return "".join(parts) + "</details>"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("v3/outputs"))
    root = parser.parse_args().out
    data = json.loads((root / "comparison.json").read_text())
    rows = [json.loads(line) for line in (root / "cases.jsonl").read_text().splitlines()]
    seeds = json.loads((root / "seeds.json").read_text())
    stats, conf = data["results"], data["settings"]
    f, m = stats["all"]["flow"], stats["all"]["milp"]
    assert len(rows) == f["n"] and all(r["flow"]["scip_checked"] and r["matching"]["scip_checked"] for r in rows)
    for name in METHODS:
        assert sum(r[name]["slots"] == r["opt"] for r in rows)==stats["all"][name]["optimal"]
    page = [f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>硬约束 Flow Matching · TE-CCL V3</title><style>{STYLE}</style><main>
    <strong>TE-CCL　/　ALLGATHER　/　V3</strong>
    <h1>{f['feasible']} 例完成通信，{f['optimal']} 例达到最短时隙</h1>
    <p>固定第二版权重，每个有发送候选的时隙只抽一次初始噪声。每一步先求最大基数的二分图匹配，再在同等发送数量下最大化模型概率总和。可行的联合动作反馈到下一步。没有贪心选边、冲突重采样或整份排程修复。</p>
    <nav><a href="#all">主实验</a><a href="#stress">压力测试</a><a href="#seeds">种子复核</a><a href="#cases">逐例动作</a></nav>
    <section>主实验种子 {conf['seed']}。直接 MILP 每个时域限定 {conf['seconds']} 秒，{m['n']-m['feasible']} 例超时。最优率按全部实例计算，最优时隙取自已验证的参考排程。所有模型及仅匹配排程均通过原始约束检查。
    <p>表中耗时按各自成功实例统计，含状态更新和约束投影，不含初始化加载、事后验证与训练。模型与等权匹配各重复 {conf['repeats']} 次取中位数，MILP 每例计时一次。
    加速倍数只用双方共同完成的实例，逐例计算 MILP 时间除以模型时间，再取中位数。耗时反映 CPU 生成完整方案的速度，未测量 GPU 通信。</p></section>"""]
    for key, label in GROUPS.items():
        page.append(f'<h2 id="{key}">{label}</h2>' + comparison(stats[key]))
    page.append('<h2 id="seeds">独立推理复核</h2><section><table><tr><th>种子</th><th>可行数</th><th>最优数</th><th>平均差距</th><th>检查的中间动作组</th></tr>')
    for h in seeds["runs"]:
        page.append(f'<tr><td>{h["seed"]}</td><td>{h["feasible"]}</td><td>{h["optimal"]}</td><td>{h["gap"]:.2%}</td><td>{h["checked_endpoints"]}</td></tr>')
    page.append(f'</table><p>各次独立运行，不择优。平均最优率 {seeds["optimal_rate"]:.2%}，平均时隙差距 {seeds["mean_gap"]:.2%}。</p></section>')
    page.append('<h2 id="cases">逐例排程</h2><p>未达到最短的实例排在前面。展开实例与策略查看每个时隙的动作。<code>i→j [s,c]</code> 表示 i 向 j 发送源节点 s 的第 c 块数据，编号从 0 开始。</p>')
    page.extend(case(r) for r in sorted(rows,key=lambda row: row["flow"]["slots"]==row["opt"]))
    (root / "report.html").write_text("".join(page)+"</main></html>",encoding="utf-8")


if __name__ == "__main__":
    main()
