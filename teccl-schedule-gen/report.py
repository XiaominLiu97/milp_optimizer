"""Self-contained offline experiment report, including expandable joint actions."""
import argparse
import html
import json
from pathlib import Path

from policy import read_split

NAMES = {"greedy": "短延迟优先", "scarcity": "稀缺优先", "bc": "行为克隆", "flow": "流匹配"}
SPLITS = {"test": "独立测试", "benchmark": "Mesh 与 DGX1", "stress": "非对称压力测试"}
STYLE = """
body{font:15px/1.65 system-ui,'Microsoft YaHei',sans-serif;color:#153449;background:#f6f8fa;margin:0}
main{max-width:1040px;margin:auto;padding:3vw}h1{font-size:30px;letter-spacing:-1px;margin:6px 0}
h2{margin:32px 0 8px;font-size:21px}p{color:#455e70}strong,b{color:#006e66}
article,details{background:white;border:1px solid #dbe3eb;border-radius:9px;margin:10px 0;padding:14px;overflow:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;white-space:nowrap}
th,td{padding:7px 10px;text-align:right;border-bottom:1px solid #e8edf2}th:first-child,td:first-child{text-align:left}
th{font-size:13px;color:#527086}summary{cursor:pointer}summary:hover{color:#08756b}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:15px}
svg{width:100%;font-size:12px}small{color:#526d80}code{display:inline-block;margin:2px;padding:2px 6px;background:#eef4f6;border-radius:4px}
.bad{color:#ad4d13}nav a{margin-right:18px;color:#006e66}ol{padding-left:28px}li{margin-bottom:8px}
"""


def curve(kind, history, best):
    hi = max(max(row["train_loss"], row["val_loss"]) for row in history)
    lo = min(min(row["train_loss"], row["val_loss"]) for row in history)
    width = max(1, len(history) - 1)
    def x(epoch):
        return 52 + 365 * (epoch - 1) / width
    def y(loss):
        return 159 - 130 * (loss - lo) / max(hi - lo, 1e-9)
    svg = ['<svg viewBox="0 0 450 190" role="img" aria-label="训练和验证损失">']
    for value in (hi, (hi+lo)/2, lo):
        yy = y(value)
        svg.append(f'<path stroke="#dce6ed" d="M52 {yy}h365"/><text x="4" y="{yy+4}">{value:.3f}</text>')
    for key, color in [("train_loss", "#00766d"), ("val_loss", "#b75b20")]:
        points = " ".join(f"{x(r['epoch']):.1f},{y(r[key]):.1f}" for r in history)
        svg.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2.4"/>')
    svg.append(f'<path stroke="#49627d" stroke-dasharray="4,4" d="M{x(best)} 16v148"/>')
    svg.append(f'<text x="52" y="181">1</text><text x="402" y="181">{len(history)}</text></svg>')
    label = "二元交叉熵" if kind == "bc" else "速度均方误差"
    return f'<article><b>{NAMES[kind]} · {label}</b>　选用第 {best} 轮' + "".join(svg) + "</article>"


def cases(rows, schedules):
    if len(rows) != len(schedules):
        raise ValueError("Mismatched schedule count")
    result = []
    for i, (row, saved) in enumerate(zip(rows, schedules), 1):
        spec = row["spec"]
        if spec != saved["spec"]:
            raise ValueError("Mismatched graph")
        title = f'{i:02d}　{html.escape(spec["name"])} · {spec["nodes"]} 卡 × {spec["chunks"]} 块'
        plans = {"最短参考": row["schedule"]}
        plans.update({NAMES[k]: v["schedule"] for k, v in saved["methods"].items()})
        summary = "　".join(f'{k} {len(v)}' for k, v in plans.items())
        result.append(f'<details><summary>{title}　｜　{summary}</summary><small>{row["graph"]}</small>')
        result.append('<details><summary>链路 · 发送 → 接收 / 容量 / 到达时隙数</summary>')
        result.extend(f'<code>{a}→{b} / {c} / {d}</code>' for a, b, c, d in spec["links"])
        result.append('</details>')
        for name, plan in plans.items():
            result.append(f'<details><summary>{name} · 每时隙发送数　{" / ".join(str(len(t)) for t in plan)}</summary><ol start="0">')
            for slot in plan:
                sends = "".join(f'<code>{a}→{b} [{s},{c}]</code>' for s,a,b,c in slot)
                result.append("<li>" + (sends or "等待到达") + "</li>")
            result.append("</ol></details>")
        result.append("</details>")
    return "".join(result)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run", type=Path, default=Path("runs"))
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--stress", type=Path, default=Path("stress32"))
    args = p.parse_args()
    run = args.run
    metrics = json.loads((run / "results.json").read_text())
    cfg = json.loads((run / "config.json").read_text())
    blocks = [f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>TE-CCL · AllGather 评测</title><style>{STYLE}</style><main>
    <strong>TE-CCL　/　ALLGATHER</strong><h1>模型能否用最少的时隙完成通信？</h1>
    <p>训练集包含 {cfg['train_slots']:,} 个时隙、{cfg['train_candidates']:,} 个候选动作和 {cfg['train_sends']:,} 次专家发送。
    下表按独立闭环排程统计。平均差距取各实例的「实际时隙 ÷ 最短时隙 − 1」的算术平均。越低越好。</p>"""]
    blocks.append('<nav>' + "".join(f'<a href="#{s}">{title}</a>' for s,title in SPLITS.items() if s in metrics) + '</nav>')
    detail = []
    for split, title in SPLITS.items():
        if split not in metrics:
            continue
        group = metrics[split]
        data = read_split(args.stress if split == "stress" else args.data, split)
        schedules = [json.loads(line) for line in (run / f"{split}_schedules.jsonl").read_text().splitlines()]
        blocks.append(f'<h2 id="{split}">{title} · {len(data)} 例</h2><article>最短时隙均值 <b>{group["expert"]["mean_slots"]:.3f}</b>')
        blocks.append('<table><tr><th>策略</th><th>达到最短</th><th>平均时隙</th><th>平均差距</th><th>最差差距</th><th>排程耗时中位数</th></tr>')
        for key, name in NAMES.items():
            if key not in group:
                continue
            v = group[key]
            blocks.append(f"""<tr><td>{name}</td><td>{v['optimal']} / {v['completed']}</td>
            <td>{v['mean_slots']:.3f}</td><td><b>{v['mean_gap']:.2%}</b></td>
            <td class="bad">{v['worst_gap']:.2%}</td><td>{v['median_ms']:.2f} ms</td></tr>""")
        blocks.append("</table>")
        if "flow" in group:
            gaps = group["flow"]["seed_gaps"]
            blocks.append(f'<p>流匹配从种子 {metrics["seed"]} 开始连续 {len(gaps)} 次评测，平均差距依次为 ' +
                          "、".join(f"{g:.2%}" for g in gaps) + '。表中使用第一次结果。</p>')
        blocks.append(f'<a href="#cases-{split}">查看逐时隙排程 ↓</a></article>')
        detail.append(f'<h2 id="cases-{split}">{title} · 实例明细</h2>' + cases(data, schedules))
    blocks.append('<p>排程耗时包含模拟状态更新和解码，计时在模型加载后开始。这里没有测量真实 GPU 通信。</p>')
    blocks.append('<h2>训练曲线</h2><p><b>绿色为训练损失</b>，<span class="bad">橙色为验证损失</span>。横轴为训练轮次，虚线为验证集闭环平均差距最低时选用的权重。</p><div class="grid">')
    for k, best in metrics["epochs"].items():
        blocks.append(curve(k, json.loads((run / f"{k}.json").read_text())["history"], best))
    blocks.append('</div><h2>逐时隙排程</h2><p>展开实例后再选择策略。每项 <code>i→j [s,c]</code> 表示节点 i 向 j 发送源节点 s 的第 c 块数据。编号从 0 开始。</p>')
    (run / "report.html").write_text("".join(blocks + detail) + "</main></html>", encoding="utf-8")


if __name__ == "__main__":
    main()
