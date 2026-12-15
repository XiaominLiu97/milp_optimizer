"""Independent V6 replay. Selection is fixed before validation or testing."""
from collections import defaultdict
from pathlib import Path
import json,sys,shutil,zipfile
from .adaptive_team import validate
from .adaptive_study import (BASE,ROOT,ARMS,digest,read_json,write_json,records,proven,same_quality,
     accelerator,control,feedback,stats,variants,plan,nominee,pair_details,instrument)
from .hard_report import check,interval,fmt

def replay(run):
    d=read_json(run/'protocol.json')
    fr=read_json(run/'freeze.json')
    dst=run/'engine'
    check(fr['protocol']==digest(run/'protocol.json') and fr['manifest']==digest(dst/'manifest.json'),'Freeze drift')
    check(d['pilotFile']==digest(run/'pilot.jsonl') and d==plan(run),'Pilot or split drift')
    check(d['baseline']==digest(BASE/'manifest.json')==read_json(BASE.parent/'audit.json')['manifest'],'Changed baseline')
    check(digest(dst/'compact_inventory.py')==d['model'] and digest(dst/'evolution_callbacks.py')==d['adapter'],'MILP or adapter drift')
    for name,h in read_json(BASE/'manifest.json')['sha256'].items():
        if name not in ('solve.py','evolution_callbacks.py','policy.json'):check(digest(dst/name)==h,'Changed '+name)
    check((dst/'solve.py').read_text(encoding='utf8')==instrument(),'Runtime beyond depth logging changed')
    e=accelerator(dst)
    for k,v in read_json(BASE/'policy.json').items():
        if k not in ('generations','evolution'):check(e.policy[k]==v,'Policy mismatch')
    prior={}
    for g in ('first','second'):
        programs=read_json(run/(g+'.json'))['programs']
        check(e.policy['generations'][g]==programs and e.policy['generations'][g+'_open']==dict(programs,trigger=None),'Unequal control')
        for k,src in programs.items():
            validate(k,src,prior.get(k))
            check(any(any(f['content']==src for f in read_json(path).get('files',[])) for path in (run/'agents').glob(g+'_'+k+'*/response.json')),'Missing Claude source')
        check(any(read_json(path)['approve'] and read_json(path.parent/'context.json')['programs']==programs
                  for path in (run/'agents').glob(g+'_review*/response.json')),'Missing review')
        prior=programs
    items={x['id']:x for ss in d['splits'].values() for x in ss}
    check(len(items)==d['eligible']==len({x['discrete'] for x in items.values()}) and all(x['depth']>0 for x in items.values()),'Duplicates or root-only pilot')
    settings={i:control(e,x['params']) for i,x in items.items()}
    expected={}
    for stage,seeds in d['seeds'].items():
        cohort='train' if stage in ('first','second') else stage
        for x in d['splits'][cohort]:
            i=x['id']
            if cohort=='train' and (i in d['screen'])!=(stage!='train'):continue
            arms=variants(stage) if stage in ('first','second') else fr['nominees'] if stage=='train' else variants(fr['generation'],fr['arm'])
            for seed in seeds:
                for key,v in arms.items():expected[stage,i,seed,key]=v
    raw=records(run/'measurements.jsonl')
    check(len(expected)==len(raw),'Incomplete factorial')
    stages=list(d['seeds'])
    order=[stages.index(x['stage']) for x in raw]
    check(order==sorted(order),'Stage reordering')
    archive=defaultdict(list)
    blocks=defaultdict(list)
    proofs={}
    shapes={}
    for r in raw:
        stage,i,seed,key=(r[f] for f in ('stage','instance_id','seed','profile'))
        gen,arm=expected.pop((stage,i,seed,key))
        choice=dict(profile=key,formulation='inventory',generation=gen,operators=ARMS[arm],settings=settings[i])
        check(r['selection']==choice and r['settings']==settings[i] and r['time_limit']==items[i]['limit'],'Changed controls')
        check(r['formulation']=='inventory' and r['warm_start']['policy']=='off' and not r['warm_start']['accepted'],'Model control')
        shape=(r['n_vars'],r['n_cons'],r['effective_topology_sha256'])
        check(shapes.setdefault(i,shape)==shape,'Formulation or topology mismatch')
        check(not r['verification_errors'] and (r['objective'] is None or r['feasible']),'Failed original verification')
        check(proven(r) or r['status']=='timelimit','Unexpected termination')
        if proven(r):check(same_quality(proofs.setdefault(i,r),r),'Conflicting proofs')
        check(set(r['operator_stats'])==set(ARMS[arm]),'Missing plugin')
        for v in r['operator_stats'].values():
            check(v['enabled']+v['skipped']==v['opportunities'],'Trigger accounting')
            if key=='open':check(v['skipped']==0,'Control being gated')
        archive[stage].append(r)
        blocks[stage,i,seed].append(r)
    scores={k:stats(v) for k,v in archive.items()}
    for g in ('first','second'):check(fr['nominees'][g]==[g,nominee(scores[g])],'Wrong nominee')
    check(fr['nominees'][nominee(scores['train'])]==[fr['generation'],fr['arm']],'Selection error')
    signals=feedback(archive['first'])
    check(signals==read_json(run/'second.json')['feedback'],'Wrong feedback')
    events=records(run/'events.jsonl')
    pivot=next(j for j,x in enumerate(events) if x['stage']=='冻结候选')
    check(not any(x['stage'] in ('validation','test') for x in events[:pivot]),'Early validation')
    check(not any('Claude Code' in x['detail'] for x in events[pivot:]),'Post-freeze search')
    for f in (run/'agents').glob('*/context.json'):
        context=f.read_text(encoding='utf8')
        check(not any(x['id'] in context for k in ('validation','test') for x in d['splits'][k]),'Data leakage')
        if f.parent.name.startswith('second_') and '_review' not in f.parent.name:
            check(read_json(f)['training_feedback']==signals,'Wrong agent evidence')
    test=archive['test']
    for seed in d['seeds']['test']:scores['seed'+str(seed)]=stats([r for r in test if r['seed']==seed])
    ci=interval(test,'adaptive')
    vs_open=interval([dict(r,profile='fixed' if r['profile']=='open' else 'adaptive') for r in test if r['profile']!='fixed'],'adaptive')
    valid,testm=[scores[k]['adaptive'] for k in ('validation','test')]
    gate=all(m['reward']>1.03 and not m['errors'] and m['active'] and not m['lost'] and not m['lostFeasible']
             and sum(v['skipped'] for v in m['operators'].values())>0 for m in (valid,testm))
    gate=bool(gate and ci[0]>1 and all(scores['seed'+str(s)]['adaptive']['reward']>1 for s in d['seeds']['test']))
    bygroup=defaultdict(list)
    for r in test:
        p=items[r['instance_id']]['params']
        t=p['TopologyParams']
        for name in (t['name'],'chunk '+str(p['InstanceParams']['num_chunks']),
                     'α ≤ 100 μs' if t['latency_us']<=100 else 'α > 100 μs',
                     '带宽倍率 < 1' if t['bandwidth_scale']<1 else '带宽倍率 ≥ 1'):
            bygroup[name].append(r)
    groups={}
    for name,part in bygroup.items():
        ms=stats(part)
        groups[name]=dict(ms['adaptive'],vsOpen=ms['adaptive']['reward']/ms['open']['reward'])
    audit=dict(ok=True,promote=gate,rows=len(raw),unique=len(items),timeouts=sum(r['status']=='timelimit' for r in raw),
       verified=sum(r['feasible'] for r in raw),proven=sum(proven(r) for r in raw),
       errors=sum(v['errors'] for r in raw for v in r['operator_stats'].values()),
       manifest=fr['manifest'],evidence=digest(run/'measurements.jsonl'),model=d['model'],freeze=digest(run/'freeze.json'),
       ci=ci,vsOpenCI=vs_open,vsOpen=testm['reward']/scores['test']['open']['reward'])
    history={'/'.join(map(str,k)):pair_details(block) for k,block in blocks.items()}
    return dict(audit=audit,groups=groups,results=scores,history=history)

def report(run,state):
    d=state['design']
    a=state['audit']
    f=state['frozen']
    result=state['results']
    scores=result['test']
    m=scores['adaptive']
    lines=['# TE-CCL V6 自适应触发实验','',
      f"训练选出 {f['generation']} / {f['arm']}。"+('通过发布门槛。' if a['promote'] else '未通过发布门槛，默认保留无插件基线。'),
      f"相对固定 MILP 的测试奖励为 {fmt(m['reward'])}，按实例聚类重采样的 95% 区间为 {fmt(a['ci'][0])} 至 {fmt(a['ci'][1])}。相对同一算子全开为 {fmt(a['vsOpen'])}，区间 {fmt(a['vsOpenCI'][0])} 至 {fmt(a['vsOpenCI'][1])}。双方都完成的 {m['solved']}/{m['n']} 对上加速为 {fmt(m['speed'])}，其中 {m['wins']} 对更快。",'',
      f"筛选 {d['pilot']} 个离散配置，{d['eligible']} 个在基线下搜索深度大于 0。训练、验证和测试分别为 "+'、'.join(str(len(s)) for s in d['splits'].values())+' 个。997 为筛选种子，3527 未用于筛选。仅考察已见拓扑家族的未见离散配置。按时延、链路窗口与容量、时隙、交换节点和块数去重，未合并节点置换同构。',
      f"正式求解 {a['rows']} 次，证明完成 {a['proven']} 次，超时 {a['timeouts']} 次，复核可行解 {a['verified']} 份。回调异常 {a['errors']} 次。",'',
      '每对计算无插件基线成本除以实验组成本，再取几何平均。已完成证明计端到端时间，未证明用两倍时限加准备时间。双方完成的真实加速单列。超时未找到解仍然是未知状态。触发策略收益比较同一代同一算子的全额执行与动态预算，包含是否启用和控制工作量两种影响。','',
      '首轮和反馈轮在相同三个训练实例上消融，open 为三算子全开。每代提名优先实际有动作、无回调异常且少丢失证明的组，再按奖励排序。其余训练实例选定代际和算子。验证和测试的 open 仅全开冻结组合。结果不用于再次选型。','']
    for k,title in [('first','第一代训练消融'),('second','第二代训练消融'),('train','扩展训练'),('validation','验证'),('test','合并测试'),('seed997','测试 · 筛选种子'),('seed3527','测试 · 独立种子')]:
        lines.extend(['## '+title,'','|方案|奖励|双方完成加速|双方完成|证明完成|新增 / 丢失证明|进入搜索树|启用 / 跳过|实际动作|','|---|---:|---:|---:|---:|---:|---:|---:|---:|'])
        for key,v in result[k].items():
            counts={field:sum(s[field] for s in v['operators'].values()) for field in ('enabled','skipped','actions')}
            label=key if k!='train' or key=='fixed' else key+' / '+f['nominees'][key][1]
            lines.append(f"|{label}|{fmt(v['reward'])}|{fmt(v['speed'])}|{v['solved']}/{v['n']}|{v['proofs']}|{v['rescued']} / {v['lost']}|{v['trees']}|{counts['enabled']} / {counts['skipped']}|{counts['actions']}|")
        lines.append('')
    lines.extend(['## 按测试配置分组','','|分组|配对|对基线|对全开|双方完成加速|','|---|---:|---:|---:|---:|'])
    for k,v in state['groups'].items():lines.append(f"|{k}|{v['n']}|{fmt(v['reward'])}|{fmt(v['vsOpen'])}|{fmt(v['speed'])}|")
    lines.extend(['','分组有重叠，样本量有限。全开组保留与自适应组相同的安全边界与调用上限。没有动作时，微小计时差不能作为算子有效的证据。','',
        '## 实验复核','','固定模型 SHA-256 `'+a['model']+'`','', '原始计时 SHA-256 `'+a['evidence']+'`'])
    (run/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')

def package(t):
    run=t.run
    f=t.state['frozen']
    folder=run/'release'
    folder.mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).with_name('fixed_solver.py'),folder/'solve.py')
    shutil.copytree(run/'engine',folder/'engine',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    splits=t.state['design']['splits']
    shapes=sorted({(x['params']['TopologyParams']['name'],x['params']['InstanceParams']['num_chunks'],x['params']['InstanceParams']['num_epochs']) for x in splits['test']})
    write_json(folder/'decision.json',dict(**t.state['audit'],arm=f['arm'],generation=f['generation'],operators=ARMS[f['arm']],shapes=shapes))
    write_json(folder/'example.json',min(splits['validation'],key=lambda x:x['lp'])['params'])
    with zipfile.ZipFile(run/'offline-solver.zip','w',zipfile.ZIP_DEFLATED) as z:
        for p in folder.rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts:z.write(p,p.relative_to(folder))

def finalize(t):
    t.state.update(**replay(t.run),status='complete')
    report(t.run,t.state)
    package(t)
    t.event('审计完成','通过发布门槛' if t.state['audit']['promote'] else '保留无插件基线')
    data=json.dumps(t.state,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')
    html=(ROOT/'adaptive-dashboard.html').read_text(encoding='utf8')
    (t.run/'dashboard.html').write_text(html.replace('/*SNAPSHOT*/null',data),encoding='utf8')
    write_json(t.run/'audit.json',t.state['audit'])
    with zipfile.ZipFile(t.run/'study.zip','w',zipfile.ZIP_DEFLATED) as z:
        for fn in ('protocol.json','pilot.jsonl','freeze.json','measurements.jsonl','events.jsonl','audit.json','dashboard.html',
                   'team.json','first.json','second.json','report.md'):
            z.write(t.run/fn,fn)
        for name in ('adaptive_callbacks','adaptive_study','adaptive_team','adaptive_report','tree_pool','fixed_solver'):
            z.write(ROOT/'milp_lab'/(name+'.py'),'source/'+name+'.py')
        z.write(ROOT/'docs/adaptive-v6.md','method.md')

def snapshot(run,state):
    data=json.dumps(state,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')
    html=(ROOT/'adaptive-dashboard.html').read_text(encoding='utf8')
    (run/'dashboard.html').write_text(html.replace('/*SNAPSHOT*/null',data),encoding='utf8')

def verify_repair(run,folder):
    from .adaptive_repair import cold_check
    primary=read_json(run/'second.json')['programs']
    state=read_json(folder/'state.json')
    check(state['primary']==run.name and state['status']=='complete','Repair origin')
    repaired=state['rounds']['repaired']['programs']
    check(state['rounds']['previous']['programs']==primary and repaired==dict(primary,trigger=repaired['trigger']),'Unexpected changes')
    cold_check(repaired['trigger'],primary['trigger'])
    check(any(read_json(p)['approve'] and read_json(p.parent/'context.json')['program']==repaired['trigger']
          for p in (folder/'agents').glob('repair_review*/response.json')),'Repair review')
    check(any(any(f['content']==repaired['trigger'] for f in read_json(p)['files'])
          for p in (folder/'agents').glob('repair_trigger*/response.json')),'Repair provenance')
    d=read_json(run/'protocol.json')
    train={x['id']:x for x in d['splits']['train'] if x['id'] in d['screen']}
    original=feedback([r for r in records(run/'measurements.jsonl') if r['stage']=='second'])
    for path in (folder/'agents').glob('repair_trigger*/context.json'):
        check(read_json(path)['training']==original,'Repair data')
    engine=accelerator(folder/'engine')
    check(digest(folder/'engine/compact_inventory.py')==d['model'] and digest(folder/'engine/evolution_callbacks.py')==d['adapter'],'Repair drift')
    rows=records(folder/'measurements.jsonl')
    required={(i,k) for i in train for k in ('fixed','previous','repaired')}
    proofs={}
    for r in rows:
        i,k=r['instance_id'],r['profile']
        required.remove((i,k))
        check(r['seed']==997 and r['time_limit']==train[i]['limit'] and not r['verification_errors'] and
              r['settings']==control(engine,train[i]['params']) and r['formulation']=='inventory' and
              r['selection']['operators']==([] if k=='fixed' else ARMS['joint']) and
              r['selection']['generation']==('repaired' if k=='repaired' else 'previous'),'Unpaired repair')
        if proven(r):check(same_quality(proofs.setdefault(i,r),r),'Invalid repair solution')
    check(not required,'Missing repair data')
    scores=stats(rows)
    check(scores['repaired']['operators']['sepa']['enabled']>0 and not scores['repaired']['errors'],'Cold start')
    return dict(id=folder.name,scores=scores,source=repaired['trigger'],evidence=digest(folder/'measurements.jsonl'),events=state['events'])

def attach_repair(run,t):
    from .adaptive_team import restore
    parent=restore(run)
    primary=parent.state
    check(primary['status']=='complete' and primary['audit']==read_json(run/'audit.json'),'Primary audit')
    primary['repair']=verify_repair(run,t.run)
    parent.save()
    snapshot(run,primary)
    report(run,primary)
    with (run/'report.md').open('a',encoding='utf8') as f:
        print('\n## 独立训练补试 · 冷启动\n',file=f)
        print('第二代分离器要求历史产出才能首次执行。修复只重写触发函数，保留三个算子。在原三个训练筛选实例上以相同种子重新计时。未用于主实验选型、测试或发布。\n',file=f)
        print('|方案|奖励|证明完成|分离器启用|提交割数|\n|---|---:|---:|---:|---:|',file=f)
        for k,v in primary['repair']['scores'].items():
            z=v['operators'].get('sepa',{})
            print(f"|{k}|{fmt(v['reward'])}|{v['proofs']}/{v['n']}|{z.get('enabled',0)}|{z.get('actions',0)}|",file=f)
    write_json(run/'repair.json',primary['repair'])
    with zipfile.ZipFile(run/'study.zip') as z,zipfile.ZipFile(run/'complete.tmp','w',zipfile.ZIP_DEFLATED) as out:
        for name in z.namelist():
            if name not in ('dashboard.html','report.md','repair.json','source/adaptive_repair.py','repair/measurements.jsonl'):
                out.writestr(name,z.read(name))
        for name in ('dashboard.html','report.md','repair.json'):out.write(run/name,name)
        out.write(t.run/'measurements.jsonl','repair/measurements.jsonl')
        out.write(ROOT/'milp_lab/adaptive_repair.py','source/adaptive_repair.py')
    (run/'complete.tmp').replace(run/'study.zip')

if __name__=='__main__':
    run=Path(sys.argv[1])
    result=replay(run)
    state=read_json(run/'state.json')
    check(all(state[k]==v for k,v in result.items()) and result['audit']==read_json(run/'audit.json'),'Archived result mismatch')
    print(json.dumps(result['audit']))
