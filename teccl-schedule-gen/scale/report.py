"""Summarize independently certified results. Never infer a solve time from a timeout."""
import csv
import json
import hashlib
from statistics import median,mean
from .suite import OUT,SIZES,suite,check,write
from v2.report import STYLE

LABEL={"ring":"双向环","grid":"二维网格","torus":"二维环面","cube":"超立方体","directed-A":"非对称 A","directed-B":"非对称 B"}


def collect():
    results=[]
    for key,spec in suite():
        def path(group):
            return OUT/group/(key+".json")
        def read(group):
            return json.loads(path(group).read_text())
        f,v,cert=read("flow42"),read("verified"),read("proof")
        if hashlib.sha256(path("flow42").read_bytes()).hexdigest()!=v["flow_sha256"]:
            raise ValueError("Stale verification")
        if not v["scip_checked"] or not f["spec"]==spec==cert["spec"]:
            raise ValueError("Wrong inputs")
        opt=cert["lower"]
        check(spec,cert["schedule"])
        if len(cert["schedule"])!=opt or opt!=v["optimal_slots"]:
            raise ValueError("Bad certificate")
        row=dict(id=key,n=spec["nodes"],name=spec["name"],links=len(spec["links"]),optimal=opt,
                 flow_slots=f["flow"]["slots"],flow_s=f["flow"]["seconds"],
                 flow_times=f["flow"]["times"],matching_slots=f["matching"]["slots"],
                 peak=v["peak"],sum_squared_candidates=v["attention_pairs"],verified=v["scip_checked"],
                 certificate=cert["method"])
        if row["flow_slots"]<opt:
            raise ValueError("Flow below bound")
        for group in ("milp","milp15"):
            m=read(group)
            if m["spec"]!=spec or m["budget"]!=(3 if group=="milp" else 15):
                raise ValueError("Mismatch")
            if m["slots"] is not None:
                check(spec,m["schedule"])
                if len(m["schedule"])!=opt:
                    raise RuntimeError("MILP disagrees with certificate")
            row[group+"_s"]=m["seconds"]
            row[group+"_slots"]=m["slots"]
            row[group+"_status"]=m["attempts"][-1]["status"]
        row["extra_ring_s"]=None
        if key=="64-ring" and path("ring90").exists():
            extra=read("ring90")
            if extra["spec"]!=spec or extra["budget"]!=90:
                raise ValueError("Ring experiment mismatch")
            if extra["schedule"]:
                check(spec,extra["schedule"])
                if extra["slots"]!=opt:
                    raise ValueError("Unexpected ring horizon")
                row["extra_ring_s"]=extra["seconds"]
        results.append(row)
    return results


def summary(rows):
    res=dict(count=len(rows),flow_feasible=sum(r["verified"] for r in rows),
             flow_optimal=sum(r["flow_slots"]==r["optimal"] for r in rows),
             mean_flow_gap=mean(r["flow_slots"]/r["optimal"]-1 for r in rows),
             flow_median_s=median(r["flow_s"] for r in rows),
             matching_optimal=sum(r["matching_slots"]==r["optimal"] for r in rows))
    for key in ("milp","milp15"):
        pairs=[r for r in rows if r[key+"_slots"] is not None]
        def med(values):
            return median(values) if pairs else None
        res[key]=dict(solved=len(pairs),optimal=sum(r[key+"_slots"]==r["optimal"] for r in pairs),
            attempts_median_s=median(r[key+"_s"] for r in rows),
            paired_flow_s=med(r["flow_s"] for r in pairs),
            paired_milp_s=med(r[key+"_s"] for r in pairs),
            paired_speedup=med(r[key+"_s"]/r["flow_s"] for r in pairs),
            paired_flow_optimal=sum(r["flow_slots"]==r["optimal"] for r in pairs))
    return res


def fmt(t):
    if t is None:
        return "—"
    return f"{1000*t:.1f} ms" if t<1 else f"{t:.2f} s"


def render(rows,report):
    p=[f"""<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>TE-CCL | 16、32、64 卡泛化实测</title><style>{STYLE}
    .meter{{height:7px;width:100%;background:#e1e9ee;border-radius:4px}}.fill{{height:7px;background:#087972;border-radius:4px}}
    </style><main><strong>TE-CCL　/　V3　/　ALLGATHER</strong><h1>16、32、64 卡的零样本泛化</h1>
    <p>直接加载第三版权重，每卡 1 块。每个规模测试 6 张图，种子 42，4 步生成。整体 {report['all']['flow_feasible']}/18 例可行，{report['all']['flow_optimal']}/18 例达到最短时隙。
    最优值通过独立下界与达到下界的完整排程确认。所有模型排程都通过 TE-CCL 原始约束检查。</p>
    <nav><a href="#quality">完成与最优</a><a href="#speed">速度</a><a href="#cases">逐图结果</a><a href="#scope">口径</a></nav>
    <h2 id="quality">可行性与最优性</h2><section><table><tr><th>规模</th><th>V3 可行</th><th>V3 最短</th><th>平均差距</th><th>等权匹配最短</th><th>MILP 3 s 最短</th><th>MILP 15 s 最短</th></tr>"""]
    for size,r in report.items():
        name="合计" if size=="all" else f"{size} 卡"
        n=r["count"]
        p.append(f'''<tr><td>{name}</td><td>{r["flow_feasible"]}/{n}</td><td><b>{r["flow_optimal"]}/{n}</b></td>
        <td>{r["mean_flow_gap"]:.2%}</td><td>{r["matching_optimal"]}/{n}</td><td>{r["milp"]["optimal"]}/{n}</td><td>{r["milp15"]["optimal"]}/{n}</td></tr>''')
    p.append('''</table><p>MILP 在本次实验中返回的可行解全部最优。超时表示在本次预算内未返回解，不能据此判定实例无解。时隙差距先逐例计算实际时隙除以最短时隙减一，再取均值。</p></section>
    <h2 id="speed">CPU 生成完整排程的耗时</h2><section><table><tr><th>规模</th><th>V3 全组中位数</th><th>共同完成</th><th>同组 V3</th><th>同组 MILP</th><th>逐例加速中位数</th></tr>''')
    for size in SIZES:
        s=report[str(size)]
        m=s["milp"]
        speed=f'{m["paired_speedup"]:.2f}×' if m["solved"] else "—"
        p.append(f'<tr><td>{size} 卡</td><td>{fmt(s["flow_median_s"])}</td><td>{m["solved"]}/6</td><td>{fmt(m["paired_flow_s"])}</td><td>{fmt(m["paired_milp_s"])}</td><td>{speed}</td></tr>')
    p.append('''</table><p>速度主对照沿用 3 秒每时域求解预算。仅对共同完成的实例计算每例 MILP 耗时除以 V3 耗时的中位数。样本很少的行不能外推到其他拓扑。</p></section>
    <h2 id="cases">逐图结果</h2><p>标为超时的数值是已经花费的时间，包含建模。候选峰值是一轮中送入模型的最大候选发送数。点开下方各实例可查看三次计时与每时隙状态。</p>''')
    ring=next(r for r in rows if r["id"]=="64-ring")
    if ring["extra_ring_s"]:
        p.append('<section><strong>补测 · 双向环</strong><p>单独放宽 64 卡环的求解上限至 90 秒，未并入两档主实验。所有双向环排程均达到最优。</p><table><tr><th>规模</th><th>时隙</th><th>V3</th><th>MILP</th><th>加速</th></tr>')
        for r in rows:
            if r["name"]=="ring":
                seconds=r["extra_ring_s"] or r["milp_s"]
                p.append(f'<tr><td>{r["n"]} 卡</td><td>{r["optimal"]}</td><td>{fmt(r["flow_s"])}</td><td>{fmt(seconds)}</td><td>{seconds/r["flow_s"]:.2f}×</td></tr>')
        p.append('</table></section>')
    for n in SIZES:
        group=[r for r in rows if r["n"]==n]
        p.append(f'<h3>{n} 卡</h3><section><table><tr><th>拓扑</th><th>最短时隙</th><th>V3 时隙</th><th>候选峰值</th><th>V3 耗时</th><th>MILP 3 s</th><th>MILP 15 s</th></tr>')
        for r in group:
            def timing(k):
                t=fmt(r[k+"_s"])
                return f'<span class="bad">超时 · {t}</span>' if r[k+"_slots"] is None else t
            tag="b" if r["flow_slots"]==r["optimal"] else 'span class="bad"'
            p.append(f'<tr><td>{LABEL[r["name"]]}</td><td>{r["optimal"]}</td><td><{tag}>{r["flow_slots"]}</{tag.split()[0]}></td><td>{r["peak"]:,}</td><td>{fmt(r["flow_s"])}</td><td>{timing("milp")}</td><td>{timing("milp15")}</td></tr>')
        p.append('</table></section>')
        for r in group:
            f=json.loads((OUT/"flow42"/(r["id"]+".json")).read_text())
            v=json.loads((OUT/"verified"/(r["id"]+".json")).read_text())
            times=" / ".join(fmt(t) for t in r["flow_times"])
            p.append(f'<details><summary>{LABEL[r["name"]]}　·　{times}</summary><p>每行显示时隙编号、合法候选数和实际发送次数。完整动作保存在 flow42/{r["id"]}.json。</p>')
            for t,(count,actions) in enumerate(zip(v["candidate_counts"],f["flow"]["schedule"])):
                p.append(f'<small>时隙 {t}　候选 {count}　发送 {len(actions)}</small><div class="meter"><div class="fill" style="width:{count/r["peak"]*100}%"></div></div>')
            p.append('</details>')
    p.append('''<h2 id="scope">评测口径</h2><section>固定使用 V3 的网络、权重、输入和精确匹配层，不再训练。二维图依次为 4×4、4×8、8×8。两张非对称图由双向环加随机有向置换边组成，容量与时延均为 1 或 2。16 卡的 4×4 环面和四维超立方体同构。结果针对这些配置，不能推断总体最优概率。
    <p>WSL CPU 单线程，模型预热后同种子三次取中位数。两档 MILP 每例各运行一次，SCIP 限制仅作用于求解，所示墙钟时间包含建模。不同任务有并行运行时段。训练、加载与事后核验均不计时。此处无交换机，无实机通信测速。</p></section></main></html>''')
    (OUT/"report.html").write_text("".join(p),encoding="utf-8")


def main():
    rows=collect()
    report={str(n):summary([r for r in rows if r["n"]==n]) for n in SIZES}
    report["all"]=summary(rows)
    print(json.dumps(report,indent=2))
    write(OUT/"summary.json",dict(summary=report,rows=rows))
    with (OUT/"cases.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    render(rows,report)


if __name__=="__main__":
    main()
