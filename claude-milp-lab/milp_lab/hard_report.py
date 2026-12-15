"""Recompute all effects from paired evidence, independently of dashboard state."""
import json,random,zipfile,sys,shutil
from collections import defaultdict
from pathlib import Path
from statistics import geometric_mean
from .hard_study import (BASE,ARMS,ROOT,read_json,write_json,digest,records,proven,same_quality,
                        cost,metrics,nominate,seal_bundle,accelerator,control,discrete)
from .backend_team import admit
from .branch_probe import summarize,probe

def check(ok,msg):
    if not ok:raise ValueError(msg)

def interval(group,arm):
    # Draw scenarios as clusters, retaining both seeds on each draw.
    ratios=defaultdict(list)
    ref={(x['instance_id'],x['seed']):x for x in group if x['profile']=='fixed'}
    for r in group:
        if r['profile']==arm:
            key=r['instance_id'],r['seed']
            ratios[key[0]].append(cost(ref[key])/cost(r))
    vals=[geometric_mean(v) for v in ratios.values()]
    rng=random.Random(7019)
    draws=sorted(geometric_mean(rng.choices(vals,k=len(vals))) for _ in range(4000))
    return [draws[99],draws[3899]]

def audit(run):
    d=read_json(run/'protocol.json')
    fr=read_json(run/'freeze.json')
    check(fr['protocol']==digest(run/'protocol.json'),'Protocol drift')
    engine=run/'engine'
    check(fr['manifest']==digest(engine/'manifest.json'),'Engine drift')
    check(d['baseline']==digest(BASE/'manifest.json')==read_json(BASE.parent/'audit.json')['manifest'],'Baseline drift')
    for name,h in read_json(BASE/'manifest.json')['sha256'].items():
        if name not in ('policy.json','evolution_callbacks.py'):check(digest(engine/name)==h,'Changed '+name)
    check(digest(engine/'evolution_callbacks.py')==d['adapter'],'Adapter drift')
    check(digest(engine/'compact_inventory.py')==d['model'],'MILP drift')
    e=accelerator(engine)
    for k,v in read_json(BASE/'policy.json').items():
        if k not in ('generations','evolution'):check(e.policy[k]==v,'Policy drift '+k)
    for gen in ('first','second'):
        programs=read_json(run/(gen+'.json'))['programs']
        check(programs==e.policy['generations'][gen],'Program drift')
        for k,src in programs.items():admit(k,src,None if gen=='first' else e.policy['generations']['first'][k])
        reviews=[read_json(x) for x in (run/'agents').glob(gen+'_review*/response.json')]
        check(any(x['approve'] for x in reviews),'No review')
    splits=d['splits']
    items={x['id']:x for split in splits.values() for x in split}
    check(len(items)==len({x['discrete'] for x in items.values()})==sum(map(len,splits.values())),'Scenario overlap')
    settings={i:control(e,x['params']) for i,x in items.items()}
    for i,x in items.items():check(x['discrete']==discrete(e,x['params']),'Discrete fingerprint mismatch')
    g,arm=fr['generation'],fr['arm']
    expected={}
    for stage,split in [('first','train'),('second','train'),('train','train'),('validation','validation'),('test','test'),('repeat','test')]:
        for x in splits[split]:
            i=x['id']
            if split=='train' and (i in d['screen'])!=(stage!='train'):continue
            for s in d['seeds']['screen' if stage in ('first','second') else stage]:
                variants=fr['nominees'] if stage=='train' else {k:(stage if stage in ('first','second') else g,k) for k in (ARMS if stage in ('first','second','test') else ['fixed',arm])}
                for k,v in variants.items():expected[stage,i,s,k]=v
    rows=records(run/'measurements.jsonl')
    check(len(rows)==len(expected),'Incomplete matrix')
    stages={k:j for j,k in enumerate(('first','second','train','validation','test','repeat'))}
    check([stages[x['stage']] for x in rows]==sorted(stages[x['stage']] for x in rows),'Invalid time order')
    proofs={}
    dims={}
    bystage=defaultdict(list)
    for r in rows:
        stage,i,s,k=(r[f] for f in ('stage','instance_id','seed','profile'))
        gen,a=expected.pop((stage,i,s,k))
        x=items[i]
        check(r['selection']==dict(generation=gen,operators=ARMS[a],profile=k,settings=settings[i],formulation='inventory'),'Selection')
        check(r['time_limit']==x['limit'] and r['warm_start']['policy']=='off' and not r['warm_start']['accepted'],'Controls')
        check(r['settings']==settings[i] and r['effective_topology_sha256']==x['fingerprint'] and r['formulation']=='inventory','Data drift')
        check(set(r['operator_stats'])==set(ARMS[a]),'Wrong plugins')
        dim=(r['n_vars'],r['n_cons'])
        check(dim==dims.setdefault(i,dim),'MILP dimension mismatch')
        check(not r['verification_errors'] and (r['objective'] is None or r['feasible']),'Invalid primal')
        check(proven(r) or r['status']=='timelimit','Unexpected termination')
        if proven(r):check(same_quality(proofs.setdefault(i,r),r),'Conflicting proofs')
        bystage[stage].append(r)
    scores={k:metrics(v) for k,v in bystage.items()}
    for name,m in scores['test'].items():
        if name=='fixed':continue
        block=bystage['test']
        m['ci']=interval(block,name)
        used={r['instance_id'] for r in block if r['profile']==name and any(z['actions'] for z in r['operator_stats'].values())}
        if used:
            active=metrics([r for r in block if r['instance_id'] in used and r['profile'] in ('fixed',name)])[name]
            m['activeSpeed']=active['speed']
            m['activeSolved']=active['solved']
    for gen in ('first','second'):check(nominate(scores[gen])==fr['nominees'][gen][1],'Screen decision')
    check(nominate(scores['train'])==g and fr['nominees'][g]==[g,arm],'Candidate selection')
    combined=[x for k in ('test','repeat') for x in bystage[k] if x['profile'] in ('fixed',arm)]
    scores['combined']=metrics(combined)
    for stage,table in scores.items():
        cohort=combined if stage=='combined' else bystage[stage]
        refs={(r['instance_id'],r['seed']):r for r in cohort if r['profile']=='fixed'}
        for k,m in table.items():
            pairs=[(refs[r['instance_id'],r['seed']],r) for r in cohort if r['profile']==k]
            m.update(newFeasible=sum(not a['feasible'] and b['feasible'] and not proven(a) for a,b in pairs),
                     lostFeasible=sum(a['feasible'] and not b['feasible'] and not proven(b) for a,b in pairs),
                     timeoutFeasible=sum(b['feasible'] and not proven(b) for a,b in pairs))
    check(all(x['instance_id'] in d['screen'] for x in bystage['first']),'Leak')
    events=records(run/'events.jsonl')
    frozen=next(i for i,x in enumerate(events) if x['stage']=='冻结候选')
    check(not any(x['stage'] in ('validation','test','repeat') for x in events[:frozen]),'Early test')
    check(not any('Claude Code' in x['detail'] for x in events[frozen:]),'Post-freeze search')
    check(not any(x['stage']=='test' and x['detail']=='完成' for x in events[:frozen]),'Post hoc choice')
    brief=read_json(run/'second.json')['feedback']
    check(all(v['reward']==round(scores['first'][k]['reward'],4) for k,v in brief['aggregate'].items())
          and set(brief['aggregate'])==set(ARMS),'Training reward drift')
    check({r['case'] for r in brief['cases']}==set(d['screen']),'Feedback cohort')
    for path in (run/'agents').glob('second_*/context.json'):
        text=path.read_text(encoding='utf8')
        check(not any(x['id'] in text for k in ('test','validation') for x in splits[k]),'Held-out case in feedback')
    gate=all(m['reward']>1.05 and not m['lost'] and not m['errors'] and m['active']>0
             for m in (scores[k][arm] for k in ('validation','combined')))
    ci=interval(combined,arm)
    result=dict(ok=True,promote=gate,rows=len(rows),unique=len(items),verified=sum(r['feasible'] for r in rows),
        proven=sum(proven(r) for r in rows),timeouts=sum(r['status']=='timelimit' for r in rows),
        errors=sum(s['errors'] for r in rows for s in r['operator_stats'].values()),
        arm=arm,generation=g,ci=ci,model=d['model'],manifest=fr['manifest'],evidence=digest(run/'measurements.jsonl'),
        freeze=digest(run/'freeze.json'))
    if any(x['tree'] for x in items.values()):
        result['probe']=summarize(run,d)['sha256']
    groups={}
    cases={}
    for split in splits:
        if split=='test':subset=combined
        elif split=='validation':subset=bystage['validation']
        else:
            subset=[dict(r,profile=arm if r['profile']==g else 'fixed') for r in bystage['train'] if r['profile'] in ('fixed',g)]
            subset+=[r for r in bystage[g] if r['profile'] in ('fixed',arm)]
        grouped=defaultdict(list)
        for x in splits[split]:
            block=[r for r in subset if r['instance_id']==x['id']]
            t=x['params']['TopologyParams']
            c=x['params']['InstanceParams']['num_chunks']
            m=metrics(block)
            cases[x['id']]=dict(m[arm],baseNodes=m['fixed']['nodes'])
            for key in [t['name'],'chunk '+str(c),'α ≤ 100 μs' if t['latency_us']<=100 else 'α > 100 μs',
                        '带宽倍率 < 1' if t['bandwidth_scale']<1 else '带宽倍率 ≥ 1',
                        '异构链路' if t.get('link_overrides') else '统一链路参数',
                        '复筛进入分支' if x['tree'] else '其余实例']:
                grouped[key].extend(block)
        groups[split]={k:metrics(v)[arm] for k,v in grouped.items()}
    return result,scores,groups,cases

def fmt(x):
    return '—' if x is None else f'{x:.4f}×'

def report(run,state):
    a=state['audit']
    k=a['arm']
    m=state['results']['combined'][k]
    d=state['design']
    lines=['# TE-CCL 固定 MILP 的 SCIP 后端实验','',
        f"冻结候选为 {a['generation']} / {k}。"+('通过预设门槛。' if a['promote'] else '未通过预设门槛，保留无自定义算子的基线。'),
        f"两种子留出测试奖励 {fmt(m['reward'])}，按实例聚类重采样的 95% 区间为 {fmt(a['ci'][0])} 至 {fmt(a['ci'][1])}。双方完成 {m['solved']}/{m['n']}，对应加速 {fmt(m['speed'])}。新增完成 {m['rescued']}，丢失完成 {m['lost']}。",'',
        f"从 {d['pilot']} 个基线样本筛选，延长复筛 {d['deep']} 个。去除 {len(d['duplicates'])} 个离散重复。训练、验证、测试分别为 "+'、'.join(str(len(d['splits'][s])) for s in ('train','validation','test'))+' 个。受控测试使用同类型拓扑上的未见配置。没有检验全新拓扑家族。',
        f"共 {a['rows']} 次正式求解，证明完成 {a['proven']}，超时 {a['timeouts']}，原模型复核通过的可行解 {a['verified']}，回调异常 {a['errors']}。",'',
        '## 口径','',
        '固定 v4 compact_inventory.py，使用同一输入对应的冻结设置、单线程、相同种子与时限，禁用热启动。奖励为配对的无插件成本除以候选成本的几何均值。证明完成用端到端时间，未证明按两倍时限加准备时间计。完成加速只统计双方证明完成的配对，超时不算不可行。未触发动作的微小波动不能归因于算子。',
        '训练内先在三例做两轮全因子筛选。每代优先选择实际生效、无错误、证明损失少的候选，再按奖励排序。其余训练实例决定最终候选。冻结后在验证和合并测试上均要求奖励超过 1.05、无证明损失、实际动作且无异常。测试所有组合仅供分析，不据此重选。','']
    for stage,title in [('first','第一代筛选'),('second','第二代筛选'),('train','扩展训练'),('validation','验证'),('test','留出测试全因子'),('repeat','留出测试复测'),('combined','冻结候选两种子'),('groups','测试分组')]:
        data=state['groups']['test'] if stage=='groups' else state['results'][stage]
        lines.extend(['## '+title,'','|方案|奖励|完成加速|双方完成|新增 / 丢失|动作覆盖|传播 / 割 / 分支次数|相对最佳单项|交互比|','|---|---:|---:|---:|---:|---:|---:|---:|---:|'])
        for name,x in data.items():
            acts=' / '.join(str(x['operators'].get(p,{}).get('actions',0)) for p in ('prop','sepa','branch'))
            if stage=='train' and name!='fixed':name+=' '+state['frozen']['nominees'][name][1]
            lines.append(f"|{name}|{fmt(x['reward'])}|{fmt(x['speed'])}|{x['solved']}/{x['n']}|{x['rescued']} / {x['lost']}|{x['active']}|{acts}|{fmt(x.get('vs_single'))}|{fmt(x.get('interaction'))}|")
        lines.append('')
    lines.extend(['交互比为组合奖励除以各单项奖励之积。大于 1 表示超过乘性预期，仍应同时查看绝对奖励和实际动作。分组有重叠。','',
        '模型 SHA-256 `'+a['model']+'`','', '证据 SHA-256 `'+a['evidence']+'`'])
    lines.extend(['','## 消融的不确定性','','按完整测试实例重采样 4,000 次。下列区间未作多重比较校正，单个种子的计时误差无法由重采样消除。有动作子集由运行结果确定，仅用于诊断。','',
            '|组合|奖励 95% 区间|有动作且双方完成|该子集加速|','|---|---|---:|---:|'])
    for name,x in state['results']['test'].items():
        if 'ci' in x:lines.append(f"|{name}|{fmt(x['ci'][0])} – {fmt(x['ci'][1])}|{x.get('activeSolved',0)}|{fmt(x.get('activeSpeed'))}|")
    lines.extend(['','## 首种子超时与可行解','','新增可行指基线未找到解且未完成证明、方案找到原模型可行解。丢失可行为反向情况。未证明的可行解不记作证明加速。','',
                  '|组合|超时|超时有解|新增可行|丢失可行|','|---|---:|---:|---:|---:|'])
    for name,x in state['results']['test'].items():
        lines.append(f"|{name}|{x['n']-x['proofs']}|{x['timeoutFeasible']}|{x['newFeasible']}|{x['lostFeasible']}|")
    if state.get('probe'):
        lines.extend(['','## 分支专项诊断','','选取复筛中出现搜索树的训练和测试实例，复用筛查种子 997，统一求解 8 秒。三组使用相同的原生 SCIP 设置。该诊断与留出测试分开统计，不能解释为泛化收益。','',
                      '|实例|方案|状态|耗时 (s)|节点|实际分支|','|---|---|---|---:|---:|---:|'])
        for x in state['probe']['cases']:
            for k in ('fixed','first','second'):
                r=x['rows'][k]
                lines.append(f"|{x['id']}|{k}|{r['status']}|{r['time']:.3f}|{r['nodes']}|{r['actions']}|")
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')

def package(run,state):
    folder=run/'release'
    folder.mkdir(exist_ok=True)
    folder.joinpath('solve.py').write_bytes(Path(__file__).with_name('fixed_solver.py').read_bytes())
    shutil.copytree(run/'engine',folder/'engine',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    splits=state['design']['splits']
    write_json(folder/'decision.json',dict(**state['audit'],topologies=sorted({x['params']['TopologyParams']['name'] for x in splits['test']})))
    write_json(folder/'example.json',splits['validation'][0]['params'])
    with zipfile.ZipFile(run/'offline-solver.zip','w',zipfile.ZIP_DEFLATED) as z:
        for path in folder.rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts:z.write(path,path.relative_to(folder))

def effects(run):
    byid=defaultdict(list)
    for r in records(run/'measurements.jsonl'):
        if r['stage']=='test':byid[r['instance_id']].append(r)
    result=[]
    for i,block in byid.items():
        summary=metrics(block)
        result.append(dict(id=i,arms={r['profile']:dict(reward=summary[r['profile']]['reward'],
            seconds=r['pipeline_seconds'],status=r['status'],gap=r['gap'],nodes=r['nodes'],objective=r['objective'],
            actions=sum(s['actions'] for s in r['operator_stats'].values())) for r in block}))
    return result

def finalize(t):
    probe(t)
    result,scores,groups,cases=audit(t.run)
    t.state.update(audit=result,results=scores,groups=groups,cases=cases,effects=effects(t.run),status='complete')
    report(t.run,t.state)
    package(t.run,t.state)
    t.event('审计完成','通过门槛' if result['promote'] else '保留无自定义算子的基线')
    html=(ROOT/'backend-dashboard.html').read_text(encoding='utf8')
    data=json.dumps(t.state,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')
    (t.run/'dashboard.html').write_text(html.replace('/*SNAPSHOT*/null',data),encoding='utf8')
    write_json(t.run/'audit.json',result)
    with zipfile.ZipFile(t.run/'study.zip','w',zipfile.ZIP_DEFLATED) as z:
        for filename in ('protocol.json','freeze.json','audit.json','report.md','dashboard.html',
                         'measurements.jsonl','events.jsonl','first.json','second.json','team.json'):
            z.write(t.run/filename,filename)
        if (t.run/'branch-probe.jsonl').exists():z.write(t.run/'branch-probe.jsonl','branch-probe.jsonl')
        for name in ('pilot','deep','extra'):
            f=ROOT/t.state['design']['pool']/(name+'.jsonl')
            z.write(f,'pool/'+f.name)
        z.write(ROOT/'docs/hard-backend-v5.md','method.md')
        for name in ('hard_callbacks','hard_study','backend_team','hard_report','branch_probe','hard_pool','fixed_solver'):
            z.write(ROOT/'milp_lab'/(name+'.py'),'source/'+name+'.py')

if __name__=='__main__':
    folder=Path(sys.argv[1])
    result=audit(folder)[0]
    check(result==read_json(folder/'audit.json'),'Reproduction mismatch')
    print(json.dumps(result))
