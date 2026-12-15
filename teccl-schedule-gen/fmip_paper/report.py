"""Report paired case-level statistics, keeping failures in the denominator."""
import json
import csv
import statistics as st
from pathlib import Path
from collections import Counter

OUT=Path(__file__).parent/'outputs'
names=['gen','fmip_ps','compact','raw']
def aggregate(rows):
    def summarize(name):
        allrows=[r['results'][name] for r in rows]
        ok=[r for r in allrows if r['slots']]
        opt=sum(r['results'][name]['slots']==r['opt'] for r in rows)
        return dict(n=len(rows),completed=len(ok),optimal=opt,
                    sum_slots=sum(r['slots'] for r in ok),
                    med_all=st.median(r['ms'] for r in allrows),
                    med_ok=st.median(r['ms'] for r in ok) if ok else None,
                    statuses=Counter(r['meta'][-1]['status'] for r in allrows) if name!='gen' else {})
    def pair(a,b):
        common=[r['results'] for r in rows if r['results'][a]['slots'] and r['results'][b]['slots']]
        if not common:
            return dict(n=0)
        return dict(n=len(common),a_ms=st.median(r[a]['ms'] for r in common),
                    b_ms=st.median(r[b]['ms'] for r in common),
                    a_over_b=st.median(r[a]['ms']/r[b]['ms'] for r in common),
                    b_faster=sum(r[b]['ms']<r[a]['ms'] for r in common),
                    b_saved_ms=st.median(r[a]['ms']-r[b]['ms'] for r in common),
                    b_slots_saved=sum(r[a]['slots']-r[b]['slots'] for r in common))
    return dict(methods={n:summarize(n) for n in names},
                paired={a+'_'+b:pair(a,b) for a,b in [('fmip_ps','gen'),('compact','gen'),
                    ('raw','gen'),('fmip_ps','compact')]})

def main():
    cases=[json.loads(f.read_text()) for f in sorted((OUT/'verified').glob('*.json'))]
    assert len(cases)==96 and all(c['config']==cases[0]['config'] for c in cases)
    totals=aggregate(cases)
    out={'all':totals}
    for split in ['test','benchmark','stress']:
        out[split]=aggregate([r for r in cases if r['split']==split])
    with (OUT/'cases.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.writer(f)
        w.writerow(['id','nodes','chunks','opt','method','slots','optimal','feasible','median_ms','status','horizons','scip_calls'])
        for c in cases:
            for name in names:
                r=c['results'][name]
                meta=r['meta'] if name!='gen' else []
                w.writerow([c['key'],c['spec']['nodes'],c['spec']['chunks'],c['opt'],name,r['slots'],
                            int(r['slots']==c['opt']),int(bool(r['slots'])),r['ms'],
                            meta[-1]['status'] if meta else r['meta']['stop'],len(meta),
                            sum('scip_ms' in d for d in meta)])
    (OUT/'summary.json').write_text(json.dumps(out,indent=2))
    print(totals)
    build_md(cases,out)

def build_md(cases,out):
    tr=json.loads((OUT/'training.json').read_text())
    sel=json.loads((OUT/'selection.json').read_text())
    main=out['all']
    mp=main['methods']
    pair=main['paired']['fmip_ps_gen']
    compact=main['paired']['fmip_ps_compact']
    names_zh={'gen':'Gen 单步起排与价值搜索','fmip_ps':'FMIP 与 Predict-and-Search、SCIP',
              'compact':'同一紧凑 MILP 单跑 SCIP','raw':'FMIP 引导采样直接二值化'}
    def f(t):
        return f'{t:.2f}' if t is not None else '—'
    rows=[]
    for k,v in mp.items():
        rows.append(f"| {names_zh[k]} | {v['completed']}/96 ({v['completed']/96:.2%}) | {v['optimal']}/96 ({v['optimal']/96:.2%}) | {f(v['med_all'])} | {f(v['med_ok'])} |")
    groups=[]
    for s,title in [('test','4–7 卡随机'),('benchmark','Mesh 与 DGX1'),('stress','8–9 卡有向压力'),('all','合计')]:
        p=out[s]['paired']['fmip_ps_gen']
        methods=out[s]['methods']
        groups.append(f"| {title} | {methods['gen']['optimal']}/{methods['gen']['n']} | {methods['fmip_ps']['optimal']}/{methods['gen']['n']} | {p['n']} | {f(p.get('b_ms'))} | {f(p.get('a_ms'))} | {f(p.get('a_over_b'))} |")
    example=next(x for x in cases if x['key']=='test-15')
    exrows=[f"| {names_zh[k]} | {v['slots'] or '未完成'} | {f(v['ms'])} |" for k,v in example['results'].items()]
    def fail(k):
        return '、'.join(x['key'] for x in cases if not x['results'][k]['slots']) or '无'
    def varying(k):
        return sum(len(set(x['results'][k]['all_slots']))>1 for x in cases)
    def shorter(a,b):
        return sum(x['results'][a]['slots']<x['results'][b]['slots'] for x in cases if x['results'][a]['slots'] and x['results'][b]['slots'])
    no_solver=sum(not any('scip_ms' in r for r in x['results']['fmip_ps']['meta']) for x in cases)
    net_share=st.median(sum(t['network_ms'] for t in r['results']['fmip_ps']['meta'])/
                        r['results']['fmip_ps']['ms'] for r in cases)
    lines=[
      '# 官方 FMIP 网络与 Gen 在 TE-CCL 上的对比','',
      f"在相同的 96 个直连 AllGather 实例中，Gen 有 {mp['gen']['optimal']} 例最优，FMIP 接 SCIP 有 {mp['fmip_ps']['optimal']} 例最优。共同完成的 {pair['n']} 例中，Gen 有 {pair['b_faster']} 例生成排程更快。FMIP 接 SCIP 耗时除以 Gen 耗时的逐例中位数为 {pair['a_over_b']:.2f}，Gen 逐例节省时间的中位数为 {pair['b_saved_ms']:.2f} ms。",'',
      '## 1. 完成率、最优率与速度','',
      '| 方案 | 可行 | 最短时隙最优 | 全部耗时中位数 (ms) | 成功耗时中位数 (ms) |',
      '|---|---:|---:|---:|---:|',*rows,'',
      '每例运行 3 次，取按耗时排序居中的那次，同时使用其耗时与排程。未完成保留在比例的分母内。两种方法的成功集合可能不同。','',
      '| 测试集合 | Gen 最优 | FMIP 接 SCIP 最优 | 共同完成 | Gen (ms) | FMIP 接 SCIP (ms) | 逐例耗时比中位数 |',
      '|---|---:|---:|---:|---:|---:|---:|',*groups,'',
      ('共同完成的所有实例，两者的通信时隙数都相同。速度差异来自排程计算，未实测 GPU 通信。' if not shorter('gen','fmip_ps') and not shorter('fmip_ps','gen') else f"共同完成时，Gen 在 {shorter('gen','fmip_ps')} 例用了更少时隙，FMIP 接 SCIP 在 {shorter('fmip_ps','gen')} 例用了更少时隙，其余相同。以上速度衡量生成排程所需的计算时间，未进行实际 GPU 通信。"),'',
      '## 2. 下游求解器的贡献','',
      f"FMIP 与 SCIP 组合中，{no_solver} 例无需调用下游 SCIP。紧凑 SCIP 和 FMIP 接 SCIP 共同完成 {compact['n']} 例，其中紧凑 SCIP 有 {compact['b_faster']} 例更快。逐例耗时比（组合除以单跑 SCIP）的中位数为 {compact['a_over_b']:.2f}。",'',
      f"按每例统计，FMIP 组合中网络推理与引导采样阶段占总耗时的中位数为 {net_share:.2%}。该阶段还包括输入转换和预测可行性检查。下游 SCIP 每个时域的 3 秒限时只管求解阶段，组合的总耗时可以超过 3 秒。",'',
      "裸 FMIP 会在当前时域失败时继续尝试更长时域。组合方案可在第一次预测失败时直接交给 SCIP，所以可能更早结束。裸模型的总完成数与组合中完全没有调用 SCIP 的实例数口径不同。",'',
      f"- FMIP 加 SCIP 未交付的实例为 {fail('fmip_ps')}。",
      f"- 紧凑 SCIP 未交付的实例为 {fail('compact')}。",
      f"- 三次计时中交付状态或时隙数有波动的实例，FMIP 加 SCIP 有 {varying('fmip_ps')} 例，紧凑 SCIP 有 {varying('compact')} 例，Gen 有 {varying('gen')} 例。",'',
      '## 3. [7 卡、每卡 2 块的第 15 例](outputs/verified/test-15.json)','',
      '| 方案 | 时隙数 | 耗时 (ms) |','|---|---:|---:|',*exrows,'',
      '该例下界为 5，原始 SCIP 已排除 5 时隙，全局最短为 6。','',
      '## 4. 训练和复核','',
      f"使用作者的 MILPGCN（12 层、64 维），在 600 例与 Gen 相同的 SCIP 专家排程上训练 {len(tr['history'])} 轮，累计训练和逐轮验证约 {tr['history'][-1]['elapsed']/3600:.2f} 小时。另以 40 例验证集每 5 轮测一次无引导采样的平均精度 AP。选中第 {sel['best']['epoch']} 轮，验证 AP 为 {sel['best']['ap']:.5f}，引导温度为 {sel['temperature']}。",'',
      '本实验按照 [FMIP 论文表 7](https://arxiv.org/pdf/2507.23390) 和官方纯整数网络实现。TE-CCL 任务使用二元发送变量，按相邻时域做可行性搜索。使用 CPU 和 SCIP，复用相同数据划分。Gen 使用原有动作模型及价值网络。只比较本组 4–9 卡问题，不据此推断更大拓扑或混合连续变量问题的表现。','',
      '每份交付的排程都通过独立回放、原始 TE-CCL 约束检查与紧凑矩阵往返校验。全局最短值使用此前独立核验的证据。训练和事后核验均不计入求解时间。','',
      '[实验设计与复现](README.md) · [逐例数据](outputs/cases.csv) · [复核结果](outputs/audit.json) · [训练记录](outputs/training.json) · [选模记录](outputs/selection.json)']
    (OUT.parent/'RESULTS.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')

if __name__=='__main__':
    main()
