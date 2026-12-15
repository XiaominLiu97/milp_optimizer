"""Rebuild the V7 factorial report and standalone solver from sealed pair records."""
from collections import Counter
from pathlib import Path
import json,shutil,zipfile,sys,subprocess
from .codesign_study import (digest,read_json,write_json,records,stats,proven,same_quality,
    OPS,ARMS,BASE,hashes,accelerator,control,discrete,now)
from .codesign_team import IDS,admit
from .hard_report import interval,check

def audit(run):
    fr=read_json(run/'freeze.json')
    d=read_json(run/'protocol.json')
    check(fr['protocol']==digest(run/'protocol.json') and d['adapter']==hashes(),'Design drift')
    check(d['baseline']==digest(BASE/'manifest.json') and d['model']==digest(run/'engine/compact_inventory.py'),'Control drift')
    check(fr['manifest']==digest(run/'engine/manifest.json'),'Bundle drift')
    e=accelerator(run/'engine')
    data=records(run/'measurements.jsonl')
    for gen in ('first','second'):
        r=read_json(run/(gen+'.json'))
        check(r['programs']==e.policy['generations'][gen] and set(r['programs'])==set(IDS),'Unreviewed code')
        for k,s in r['programs'].items():
            admit(k,s)
            check(any(a.get('approve') and a['files'][0]['content']==s for f in (run/'agents').glob('*_'+k+'*/response.json')
                     for a in [read_json(f)] if a.get('files')),'Specialist source missing '+k)
        check(any(read_json(f)['approve'] and read_json(f.parent/'context.json')['programs']==r['programs']
             for f in (run/'agents').glob(gen+'_review*/response.json')),'Review missing')
        check(len(read_json(run/(gen+'-checks.json')))==12,'Missing original checks')
    splits=d['splits']
    allcases=[x for group in splits.values() for x in group]
    check(len({x['discrete'] for x in allcases})==len(allcases),'Leakage')
    for x in allcases:check(x['discrete']==discrete(e,x['params']) and x['depth']>0,'Case provenance')
    expected=0
    results={}
    for stage,seeds in d['seeds'].items():
        group=[r for r in data if r['stage']==stage]
        items=splits.get(stage,splits['train'])
        if stage in ('first','second','train'):
            items=[x for x in items if (x['id'] in d['screen'])==(stage!='train')]
        gen=stage if stage in ('first','second') else fr['generation']
        for x in items:
            for seed in seeds:
                part=[r for r in group if r['instance_id']==x['id'] and r['seed']==seed]
                expected+=len(ARMS)
                check(Counter(r['profile'] for r in part)==Counter(ARMS.keys()),'Missing or extra pair')
                for r in part:
                    a=r['profile']
                    check(r['selection']==dict(profile=a,settings=control(e,x['params']),formulation='inventory',
                            operators=ARMS[a],generation=gen,codesign=a in ('milp','joint')),'Arm drift')
                    check(r['settings']==r['selection']['settings'] and r['time_limit']==x['limit'] and
                          r['warm_start']['policy']=='off' and not r['verification_errors'] and
                          (r['objective'] is None or r['feasible']) and (proven(r) or r['status']=='timelimit'),'Invalid solve')
                    check(all(same_quality(r,b) for b in part if proven(r) and proven(b)),'Proof mismatch')
        results[stage]=stats(group)
    check(expected==len(data),'Unpaired observation')
    test=[r for r in data if r['stage']=='test']
    training=stats([r for r in data if r['stage'] in (fr['generation'],'train')])
    reward=results['test']
    joint=reward['joint']
    ci=interval(test,'joint')
    intervals={k:interval(test,k) for k in ('joint','milp','scip')}
    conditional=[dict(r,profile='fixed' if r['profile']=='milp' else 'joint') for r in test if r['profile'] in ('milp','joint')]
    intervals['backend_increment']=interval(conditional,'joint')
    byseed={str(seed):stats([x for x in test if x['seed']==seed]) for seed in d['seeds']['test']}
    bytop={name:stats([x for x in test if x['instance_id'].startswith(name+'-')]) for name in sorted({x['instance_id'].split('-')[0] for x in test})}
    criteria=dict(validation=results['validation']['joint']['reward']>1.03,test=joint['reward']>1.03,
          repeat=all(s['joint']['reward']>1 for s in byseed.values()),precision=ci[0]>1,
          proof_retention=all(not s['joint']['lost'] and not s['joint']['lostFeasible'] for s in results.values()),
          plugins=joint['active']>0 and not any(m['errors'] for s in results.values() for m in s.values()))
    return dict(total=expected,generation=fr['generation'],manifest=fr['manifest'],measurements=digest(run/'measurements.jsonl'),
        results=results,training=training,byseed=byseed,bytop=bytop,ci=ci,intervals=intervals,criteria=criteria,promote=all(criteria.values()),
        backend_increment=joint['reward']/reward['milp']['reward'],milp_increment=joint['reward']/reward['scip']['reward'],
        model={k:sum(r['model_stats'][k] for r in test if r['profile']=='joint') for k in ('project','form','pack','symmetry','strength')},
        nvars={k:sum(r['n_vars'] for r in test if r['profile']==k) for k in ARMS},time=now())

def package(run,a,d):
    dest=run/'release'
    dest.mkdir(exist_ok=True)
    shutil.copytree(run/'engine',dest/'engine',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    shutil.copyfile(Path(__file__).with_name('codesign_solver.py'),dest/'solve_v7.py')
    shapes=sorted({(p['TopologyParams']['name'],p['InstanceParams']['num_chunks'],p['InstanceParams']['num_epochs'])
              for x in d['splits']['train'] for p in [x['params']]})
    write_json(dest/'decision.json',dict(generation=a['generation'],manifest=a['manifest'],promote=a['promote'],operators=OPS,shapes=shapes))
    p=next(x['params'] for x in d['splits']['train'] if x['params']['TopologyParams']['name']=='Mesh')
    p={**p,'TopologyParams':dict(p['TopologyParams'],latency_us=183,bandwidth_scale=1.12,link_overrides=[],chunk_size=.062),
       'InstanceParams':dict(p['InstanceParams'],num_chunks=2,num_epochs=10)}
    write_json(dest/'example.json',p)
    (dest/'README.md').write_text("""# TE-CCL V7
使用 Python 3.10+ 与 engine/requirements.txt 中的依赖。在解压目录运行

    python solve_v7.py --input example.json --output answer.json --mode auto --time-limit 30

auto 按 decision.json 的离线结论运行，未通过或超出训练形状则用 fixed。可显式指定 fixed、milp、scip、joint 比较四组。研究模式仅限纯 GPU 的 PAPER AllGather。求解不发 API 请求。status 为 timelimit 时仅报告当前界和已核验的可行解，不表示最优。
""",encoding='utf8')
    for mode in ('auto','joint'):
        out=run/('smoke-'+mode+'.json')
        subprocess.run([sys.executable,str(dest/'solve_v7.py'),'--input',str(dest/'example.json'),'--output',str(out),'--mode',mode],check=True)
        check(read_json(out)['status']=='optimal' and read_json(out)['feasible'],'Failed release verification')
    check(same_quality(*[read_json(run/('smoke-'+k+'.json')) for k in ('auto','joint')]),'Release disagreement')
    with zipfile.ZipFile(run/'TE-CCL-V7.zip','w',zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dest.rglob('*')):
            if f.is_file() and '__pycache__' not in f.parts and f.suffix!='.pyc':z.write(f,f.relative_to(dest))
        check(z.testzip() is None,'Corrupt archive')

def report(t,a):
    scores=a['results']
    m=scores['test']['joint']
    text=['# TE-CCL V7 联合设计实验','',
        '13 个角色由 Claude Code 调度。总控安排 5 个 MILP 专家、6 个后端专家设计代码，另由数学复核专家审查。实验控制程序独立求解与验算。',
        '本轮在训练初筛后改写'+'、'.join(t.state['team'][k]['title'] for k in t.state['rounds']['second']['rewritten'])+'，冻结'+('第一代' if a['generation']=='first' else '第二代')+'。'+('通过上线门槛。' if a['promote'] else '未通过全部上线门槛，默认保留基线。'),'',
        f"沿用 V6 的 23 个分支难例。训练初筛 3 例、其余训练 8 例、验证 4 例、测试 8 例。测试每例两个种子，其中 997 用于难例筛选，4621 是新增种子。共 {a['total']} 次串行冷启动求解，另做小规模原模型核验。",'',
        '|阶段|每组次数|仅 MILP|仅 SCIP|联合|加入后端的增量|联合完成证明|基线完成证明|',
        '|---|---:|---:|---:|---:|---:|---:|---:|']
    for label,s in list(zip(['第一代初筛','第二代初筛','其余训练','冻结代全部训练','验证','测试'],[scores['first'],scores['second'],scores['train'],a['training'],scores['validation'],scores['test']]))+list(a['byseed'].items())+list(a['bytop'].items()):
        j=s['joint']
        text.append(f"|{label}|{j['n']}|{s['milp']['reward']:.3f}×|{s['scip']['reward']:.3f}×|{j['reward']:.3f}×|{j['reward']/s['milp']['reward']:.3f}×|{j['proofs']}|{s['fixed']['proofs']}|")
    text+=['','固定组沿用 V4 稀疏库存 MILP 和相同设置。每组以配对成本比的几何平均值计分，大于 1 表示受益。完成证明按端到端耗时计，未完成按两倍时限加准备耗时计。含超时的比值不能解释为纯耗时加速。后端增量使用仅 MILP 组成本除以联合组成本。','',
          f"测试中，基线与联合组共同完成证明 {m['solved']} 对，联合组更快 {m['wins']} 对。联合成本比按实例聚类重采样的 95% 区间为 {a['ci'][0]:.3f} 至 {a['ci'][1]:.3f}。测试沿用既有实例，不能代表全新拓扑。",'',
          '## 测试联合组的实际操作','',f"共消除 {a['model']['project']} 个库存变量，其中 {a['model']['form']} 个使用补集表达式。合并 {a['model']['pack']} 条发送约束，加入 {a['model']['symmetry']} 条对称性约束和 {a['model']['strength']} 条首跳可达性不等式。",'','|后端插件|调用|跳过|有效动作|错误|','|---|---:|---:|---:|---:|']
    for k,v in m['operators'].items():text.append(f"|{k}|{v['calls']}|{v['skipped']}|{v['actions']}|{v['errors']}|")
    text+=['','## 测试集的不确定性','','8 个实例按实例聚类重采样 4,000 次，每次保留两个随机种子。以下为 95% 区间。','']
    for label,k in [('仅 MILP','milp'),('仅 SCIP','scip'),('联合','joint'),('新 MILP 上的后端增量','backend_increment')]:
        lo,hi=a['intervals'][k]
        text.append(f'- {label} 为 {lo:.3f} 至 {hi:.3f}')
    text+=['','预求解按禁用接收点后的最早到达时间固定变量。传播逐条验证，分离器重建完整时空割，分支只在合法候选上执行，启发式解须通过 SCIP。插件动作计数不能直接解释为单个插件的因果收益。','',
           '通过条件和逐项判断见 protocol.json、audit.json。每次耗时与检查见 measurements.jsonl。离线求解示例见 release/README.md。']
    (t.run/'report.md').write_text('\n'.join(text)+'\n',encoding='utf8')

def finalize(t):
    a=audit(t.run)
    package(t.run,a,t.state['design'])
    report(t,a)
    t.state.update(status='complete',audit=a)
    t.event('审计完成','启用联合方案' if a['promote'] else '保留基线')
    html=(Path(__file__).parents[1]/'codesign-dashboard.html').read_text(encoding='utf8')
    snap=json.dumps(t.state,ensure_ascii=True,allow_nan=False).replace('<','\\u003c')
    (t.run/'dashboard.html').write_text(html.replace('<script src="runs/codesign/latest.js"></script>','<script>window.snapshot='+snap+';</script>'),encoding='utf8')
    write_json(t.run/'audit.json',a)
