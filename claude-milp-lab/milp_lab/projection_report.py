"""Independent validation of paired projection measurements."""
from pathlib import Path
import json,sys,hashlib,math
from itertools import product
from zipfile import ZipFile,ZIP_DEFLATED
from .operator_study import digest,read_json,write_json,paired,score,failed,proven,same_quality,SOURCE
from .operator_report import export

def finalize(run):
    plan=read_json(run/'plan.json')
    state=read_json(run/'state.json')
    f=read_json(run/'freeze.json')
    bundle=run/'bundle'
    selector=read_json(bundle/'policy.json')
    manifest=read_json(bundle/'manifest.json')
    if f['plan']!=digest(run/'plan.json') or f['manifest']!=digest(bundle/'manifest.json'):raise ValueError('Frozen files changed')
    for name,expected in manifest['sha256'].items():
        if digest(bundle/name)!=expected:raise ValueError(name)
    if selector['selector']!=read_json(SOURCE/'bundle/policy.json')['selector']:raise ValueError('Wrong parent policy')
    if selector['programs']!=read_json(run.parent/'programs.json')['programs']:raise ValueError('Programs mismatch')
    raw=(run/'measurements.jsonl').read_bytes().splitlines(keepends=True)
    rows=list(map(json.loads,raw))
    train=[x for x in rows if x['stage']=='train']
    if rows[:len(train)]!=train or hashlib.sha256(b''.join(raw[:len(train)])).hexdigest()!=f['training']:raise ValueError('Training changed')
    arms=['arrival','arrival.heur']
    champion=min(arms,key=lambda k:score([r for r in train if r['profile']==k],plan['limit']))
    if not (champion==f['champion']==state['champion']==selector['arrival_policy']):raise ValueError('Selection mismatch')
    items=plan['items']
    seen=set()
    prior=read_json(run.parent/'plan.json')
    def entry(i):return json.dumps(i['params'],sort_keys=True)
    for k in ('training','validation','configuration_test','topology_test'):
        seen.update(map(entry,prior[k]))
    for group in items.values():
        for i in group:
            if entry(i) in seen:raise ValueError('Duplicate input')
            seen.add(entry(i))
    results={}
    gates={}
    if len(rows)!=sum(len(x)*6 for x in items.values()):raise ValueError('Unexpected row count')
    for stage,group in items.items():
        data=[r for r in rows if r['stage']==stage]
        seeds=plan['train_seeds' if stage=='train' else 'test_seeds']
        index={(r['instance_id'],r['seed'],r['profile']):r for r in data}
        if set(index)!=set(product([i['id'] for i in group],seeds,['v2']+arms)):raise ValueError('Incomplete matrix')
        for (i,s,k),r in index.items():
            b=index[i,s,'v2']
            if (r['settings']!=b['settings'] or r['effective_topology_sha256']!=b['effective_topology_sha256']
                    or r['time_limit']!=8 or r['verification_errors'] or r['warm_start']['policy']!='off'
                    or r['objective'] is not None and not r['feasible']):raise ValueError('Unmatched control')
            if k!='v2' and (r['formulation']!='arrival' or set(r['operator_stats'])!=({'heur'} if k==arms[1] else set())):raise ValueError('Projection mismatch')
            if proven(r) and proven(b) and not same_quality(b,r):raise ValueError('Conflicting proofs')
        results[stage]={k:paired(data,k) for k in arms}
        if stage!='train':
            q=results[stage][champion]
            gates[stage]=bool(q['count']==len(group) and q['geo']>=1.05 and all(c['ratio']>=.8 and not c['errors'] for c in q['cases']))
    if gates!=state['gates']:raise ValueError('Gate mismatch')
    for k,group in results.items():
        for arm,v in group.items():
            saved=state['results'][k][arm]
            if saved['cases']!=v['cases'] or (v['geo']!=saved['geo'] and not math.isclose(saved['geo'],v['geo'],rel_tol=1e-12)):raise ValueError('Result mismatch')
    audit=dict(integrity=True,eligible=all(gates.values()) and not any(map(failed,rows)),manifest=f['manifest'],
            gates=gates,experiments=len(rows),optimal=sum(r['status']=='optimal' for r in rows),
            infeasible=sum(r['status']=='infeasible' for r in rows),timeouts=sum(r['status']=='timelimit' for r in rows),
            callback_errors=sum(map(failed,rows)),heur_accepted=sum(r.get('operator_stats',{}).get('heur',{}).get('actions',0) for r in rows))
    write_json(run/'audit.json',audit)
    state.update(status='completed',audit=audit,results=results)
    write_json(run/'state.json',state)
    (run/'progress.js').write_text('window.projection='+json.dumps(state,ensure_ascii=True,allow_nan=False)+';',encoding='utf8')
    report=['# 流变量投影 · 独立复评','',f"冻结组合 `{champion}`，{'通过门槛' if audit['eligible'] else '未达门槛'}。共 {len(rows)} 行，最优 {audit['optimal']}，不可行 {audit['infeasible']}，限时 {audit['timeouts']}，启发式接受 {audit['heur_accepted']} 个解。",
        '','只覆盖无交换机的 PAPER 目标。投影去掉可由到达事件精确恢复的变量，并在建模阶段固定过早流，加入同一链路的前缀不等式。arrival.heur 在上述模型上增加 Agent 生成的调度启发式。两组都与 v2 配对，按完整同质量证明的场景对耗时中位数之比取几何平均。DGX1 仅对本轮的 Mesh 训练留出，第一轮已见。','','| 集合 | 组合 | 完整 / 总数 | 速度比 |','|---|---|---:|---:|']
    detail=['','| 样例 | 组合 | v2 秒 | 投影秒 | 速度比 | 状态 |','|---|---|---:|---:|---:|---|']
    ratio=lambda x:f'{x:.3f}×' if x is not None else '—'
    for stage,group in results.items():
        for k,q in group.items():
            report.append(f"| {stage} | {k} | {q['count']}/{len(q['cases'])} | {ratio(q['geo'])} |")
            for c in q['cases']:
                detail.append(f"| {c['id']} | {k} | {c['base']:.3f} | {c['seconds']:.3f} | {ratio(c['ratio'])} | {', '.join(c['statuses'])} |")
    report+=['','## 所有集合按组累计','','| 组别 | 计次 | 变量 | 约束 | LP 迭代 | SCIP 秒 | 端到端秒 |','|---|---:|---:|---:|---:|---:|---:|']
    for arm in ['v2',*arms]:
        group=[r for r in rows if r['profile']==arm]
        total=lambda k:sum(r[k] for r in group)
        report.append(f"| {arm} | {len(group)} | {total('n_vars')} | {total('n_cons')} | {total('lp_iterations')} | {total('solve_seconds'):.3f} | {total('pipeline_seconds'):.3f} |")
    (run/'report.md').write_text('\n'.join(report+detail)+'\n',encoding='utf8')
    with ZipFile(run/'research-bundle.zip','w',ZIP_DEFLATED) as z:
        for name in ['manifest.json',*manifest['sha256']]:z.write(bundle/name,name)
        for name in ('plan.json','measurements.jsonl','report.md','audit.json','freeze.json'):z.write(run/name,name)
    export(run.parent)

if __name__=='__main__':finalize(Path(sys.argv[1]))
