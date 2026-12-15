"""One run owns the live agents, fresh training, frozen holdouts and publication."""
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import uuid

from .storage import read_json,write_json,fingerprint

ROOT=Path(__file__).resolve().parents[1]
STAGES=[('milp','MILP Agent 团队','agent'),('search','广泛 SCIP 参数搜索','program'),
        ('selector','特征选择器训练与冻结','program'),('calibration','新配置校准','program'),
        ('validation','NDv2 拓扑验证','program'),('topology_test','DGX2 冻结测试','program'),
        ('configuration_test','新参数配置测试','program'),('audit','精确性与数据审计','program'),
        ('publish','发布或保留已验证版本','program'),('report','最终 Agent 报告','agent')]


def now():return datetime.now(timezone.utc).isoformat()


def load(path,default=None):
    try:return read_json(path)
    except (OSError,ValueError):return default


def replace_snapshot(tmp,path):
    # DrvFS can briefly reject replace while a Windows reader has the old file open.
    import time
    for attempt in range(30):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt==29:raise
            time.sleep(.08)


def atomic_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp');write_json(tmp,value);replace_snapshot(tmp,path)


class Progress:
    def __init__(self,run):
        self.run=run;self.lock=threading.RLock()
        self.value={'id':run.name,'status':'running','started_at':now(),'current_stage':'milp',
            'stages':[{'id':i,'label':label,'kind':kind,'status':'pending'} for i,label,kind in STAGES],
            'split':{'training':['Mesh','DGX1'],'validation':['NDv2'],'test':['DGX2']}}
        self.save()

    def save(self):
        with self.lock:
            self.value['updated_at']=now();atomic_json(self.run/'state.json',self.value)

    def update(self,**kwargs):
        with self.lock:self.value.update(kwargs);self.save()

    def stage(self,name,status='running',**kwargs):
        with self.lock:
            stage=next(s for s in self.value['stages'] if s['id']==name)
            changed=stage['status']!=status
            if status=='running':stage.setdefault('started_at',now());self.value['current_stage']=name
            if status in ('completed','failed','skipped'):stage.setdefault('finished_at',now())
            stage.update(status=status,**kwargs);self.save()
            if changed:
                with (self.run/'events.jsonl').open('a',encoding='utf-8') as f:
                    f.write(json.dumps({'timestamp':now(),'stage':name,'status':status},ensure_ascii=False)+'\n')


def acquire_lock(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    for _ in range(2):
        try:
            fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
            with os.fdopen(fd,'w') as f:json.dump({'pid':os.getpid()},f)
            return
        except FileExistsError:
            existing=load(path,{}) or {};pid=existing.get('pid')
            if not isinstance(pid,int) or pid<=0:raise RuntimeError('Pipeline lock is invalid; inspect it before restarting')
            try:os.kill(pid,0)
            except ProcessLookupError:path.unlink();continue
            raise RuntimeError('Another full pipeline is already running')
    raise RuntimeError('Could not acquire pipeline lock')


def run_child(script,args,log_path,observe=None):
    # Numerical workers need no gateway credentials.
    env={k:v for k,v in os.environ.items() if not k.startswith(('ANTHROPIC_','OPENAI_','MILP_BRIDGE_'))}
    with log_path.open('wb') as log:
        child=subprocess.Popen([sys.executable,str(ROOT/script),*map(str,args)],cwd=ROOT,stdout=log,stderr=log,env=env)
        try:
            while child.poll() is None:
                if observe:observe()
                time.sleep(1)
            if observe:observe()
            if child.returncode:raise RuntimeError(f'{script} exited {child.returncode}; see {log_path.name}')
        finally:
            if child.poll() is None:
                child.terminate()
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:child.kill();child.wait()


def audit_pipeline(run,model_run):
    search=run/'search';adaptive=run/'adaptive';source=read_json(model_run/'frozen_candidate.json')
    assert source['training_only'] and source['exact_training_passed']
    assert not list((model_run/'measurements').glob('*-test.json'))
    assert not list((model_run/'measurements').glob('*-validation.json'))
    rows=[json.loads(l) for l in (search/'measurements.jsonl').read_text().splitlines()]
    assert all(r['stage'] in ('screen','refine') for r in rows)
    plan=read_json(search/'plan.json');profiles=read_json(search/'search-space.json')
    finalists=read_json(search/'screen-selection.json')['finalists']
    expected={('screen',identifier,plan['screen_seed'],name) for identifier in plan['screen_ids'] for name in profiles}
    expected.update(('refine',c['id'],seed,name) for c in plan['training'] for seed in plan['refine_seeds'] for name in ['default']+finalists)
    keys=[(r['stage'],r['instance_id'],r['seed'],r['profile']) for r in rows]
    assert len(keys)==len(set(keys)) and set(keys)==expected
    source_data=read_json(adaptive/'training.json')
    assert source_data['rows']==[r for r in rows if r['stage']=='refine']
    assert source_data['instances']==plan['training']
    assert Path(read_json(adaptive/'source-training.json')['source']).resolve()==search.resolve()
    assert read_json(adaptive/'audit.json')['passed']
    model=read_json(model_run/'frozen_candidate.json')
    assert fingerprint(model_run/model['candidate'])==model['candidate_sha256']
    policy=read_json(adaptive/'accelerator/policy.json')
    assert policy['source_candidate_sha256']==model['candidate_sha256']
    result={'passed':True,'fresh_search_measurements':len(rows),'fresh_adaptive_measurements':len((adaptive/'measurements.jsonl').read_text().splitlines()),
        'model_source_run':str(model_run),'training_source_run':str(search),'no_historical_training_import':True,
        'model_phase_and_search_have_no_holdout_solves':True,'same_candidate_throughout':True}
    write_json(run/'audit.json',result);return result


def publication_decision(summary,audit):
    reasons=[]
    if not audit.get('passed'):reasons.append('audit_failed')
    if not summary.get('certified'):reasons.append('calibration_or_validation_failed')
    for name,r in summary['comparisons'].items():
        if r['quality_mismatches'] or r['proof_regressions']:reasons.append(name+'_quality_or_proof_regression')
    config=summary['comparisons']['configuration_test']
    chosen=[c for c in config['cases'] if c['id'] in config['selected_cases']]
    if not chosen or any(not c['all_pairs_proven_equal'] or c['speedup']<.8 for c in chosen):
        reasons.append('selected_configuration_test_not_safe')
    return {'approved':not reasons,'reasons':reasons}


def publish(run,summary,audit):
    decision=publication_decision(summary,audit);active=ROOT/'teams/adaptive-active.json'
    previous=load(active,{}) or {};write_json(run/'previous-deployment.json',previous)
    if decision['approved']:
        bundle=run/'adaptive/accelerator';freeze=read_json(run/'adaptive/freeze.json')
        if hashlib.sha256((bundle/'manifest.json').read_bytes()).hexdigest()!=freeze['manifest_sha256']:raise ValueError('Publish checksum mismatch')
        entry={'bundle':bundle.relative_to(ROOT).as_posix(),'certified':True,
            'evaluation':(run/'adaptive/report.md').relative_to(ROOT).as_posix(),'pipeline_run':run.relative_to(ROOT).as_posix(),
            'scope':'Feature-conditioned exact MILP; uncovered structures fall back to default SCIP',
            'manifest_sha256':freeze['manifest_sha256']}
        result={**decision,'status':'published','active':entry}
        # The single atomic active pointer is the deployment commit point.
        write_json(run/'release.json',{**result,'status':'prepared'})
        atomic_json(active,entry)
        try:atomic_json(ROOT/'teams/backend-tuning-active.json',{'run':(run/'adaptive').relative_to(ROOT).as_posix(),'kind':'adaptive'})
        except OSError:result['dashboard_pointer_warning']='Active deployment committed; dashboard summary pointer could not be updated'
    else:result={**decision,'status':'retained_previous','active':previous}
    write_json(run/'release.json',result);return result


def run_pipeline(project,config,output_root,team):
    from .dataset_split import validate_protocol
    from .orchestrator import load_project
    from .recipe_workflow import optimize_recipes
    from .team import validate_team
    from .agents import ClaudeBackend,redact
    team=validate_team(team);project=Path(project).resolve();protocol=validate_protocol(project,load_project(project))
    required={'train':{'Mesh','DGX1'},'validation':{'NDv2'},'test':{'DGX2'}}
    if not protocol or any(set(protocol['groups'][k])!=v for k,v in required.items()):raise ValueError('Full pipeline needs its unified topology split')
    if config['gap_limit']!=0:raise ValueError('Full pipeline requires gap=0')
    output_root=Path(output_root).resolve();lock=output_root/'.pipeline.lock';acquire_lock(lock)
    run=output_root/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]);run.mkdir()
    progress=Progress(run);stop=threading.Event()
    def heartbeat():
        while not stop.wait(3):progress.save()
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
    try:
        snapshot=run/'implementation';snapshot.mkdir()
        for source in [Path(__file__),ROOT/'milp_lab/recipe_workflow.py',ROOT/'milp_lab/scip_selector.py',ROOT/'milp_lab/backend_tuning.py',
                       ROOT/'tools/tune_scip_backend.py',ROOT/'tools/benchmark_adaptive_backend.py',ROOT/'tools/audit_adaptive_backend.py']:
            shutil.copyfile(source,snapshot/source.name)
        write_json(run/'team.json',team);write_json(run/'config.json',config);write_json(run/'split_protocol.json',protocol)
        # Plan all downstream inputs before any API or solver work.
        from tools.benchmark_adaptive_backend import plan as adaptive_plan
        from .backend_tuning import make_plan
        write_json(run/'search/plan.json',make_plan());write_json(run/'adaptive/plan.json',adaptive_plan())
        progress.stage('milp')
        model_run=optimize_recipes(project,config,ROOT/'runs/exact-team',team,training_only=True,
            on_run=lambda p:progress.update(agent_run=p.relative_to(ROOT).as_posix()))
        frozen=read_json(model_run/'frozen_candidate.json')
        progress.stage('milp','completed',result={'formulation_accepted':frozen['formulation_accepted'],'recipes':frozen['recipes'],
                                                'heldout_solves':0,'agent_run':model_run.relative_to(ROOT).as_posix()})
        # The optional training-approved agent proposal joins the broader portfolio.
        search_plan=read_json(run/'search/plan.json');proposal=frozen.get('selected_settings')
        if proposal and proposal not in search_plan['profiles'].values():
            search_plan['profiles']['agent_proposal']=proposal;write_json(run/'search/plan.json',search_plan)
        progress.stage('search')
        run_child('tools/tune_scip_backend.py',['--source-run',model_run,'--output',run/'search','--training-only'],run/'search.log',
            lambda:progress.stage('search',progress=load(run/'search/progress.json',{}) or {}))
        search=read_json(run/'search/summary.json')
        progress.stage('search','completed',result={'profiles':search['profile_count'],'measurements':search['measurements'],
            'challenger':search['challenger'],'heldout_solves':0})
        progress.stage('selector')
        def adaptive_progress():
            stage=load(run/'adaptive/progress.json',{}) or {};phase=stage.get('stage')
            if (run/'adaptive/freeze.json').exists():
                progress.stage('selector','completed',result={'training_source':'current_run/search','frozen_before_calibration':True})
            for name in ('calibration','validation','topology_test','configuration_test'):
                result=load(run/'adaptive'/f'{name}-summary.json')
                if result:
                    gate=load(run/'adaptive'/f'{name}-gate.json')
                    progress.stage(name,'completed',result={'selected_calls':result['selected_calls'],'total_calls':result['total_calls'],
                        'speedup':result['geomean_completed_case_speedup'],'proof_regressions':len(result['proof_regressions']),
                        'gate':gate,'complete_cases':sum(c['all_pairs_proven_equal'] for c in result['cases']),'cases':len(result['cases'])})
                elif phase==name:progress.stage(name,progress=stage)
        run_child('tools/benchmark_adaptive_backend.py',['--source-run',model_run,'--training-run',run/'search','--output',run/'adaptive'],
            run/'adaptive.log',adaptive_progress)
        adaptive_progress();summary=read_json(run/'adaptive/summary.json')
        progress.stage('audit')
        run_child('tools/audit_adaptive_backend.py',[run/'adaptive'],run/'audit.log')
        audit=audit_pipeline(run,model_run);progress.stage('audit','completed',result=audit)
        progress.stage('publish');release=publish(run,summary,audit)
        progress.stage('publish','completed',result=release);progress.update(release=release)
        progress.stage('report')
        reporter=next(n for n in team['nodes'] if n['id']=='reporter');wd=model_run/'workspaces/reporter/pipeline_report';wd.mkdir(parents=True)
        context={'release':release,'comparisons':summary['comparisons'],'audit':audit,
                 'scope':'Report only. Candidate and all selection rules are frozen; no further optimization.'}
        write_json(wd/'context.json',context)
        write_json(wd/'invocation.json',{'node_id':'reporter','role':'reporter','model':config['claude']['model'],'backend':'claude_code','skills':[]})
        try:
            result=ClaudeBackend({**config['claude'],'prompt_override':reporter['prompt'],'skills':[]}).call('reporter',context,wd)
            write_json(wd/'response.json',result);progress.stage('report','completed',result={'summary':result['summary']})
        except Exception as exc:
            progress.stage('report','completed',result={'agent_failed':True,'error':redact(str(exc)), 'fallback':'deterministic report'})
        text=['# 一键完整优化流程','',f"发布结果：{release['status']}。",'',
              '统一划分：Mesh/DGX1 训练与配置校准；NDv2 验证；DGX2 测试。',
              '本次真实调用模型团队，参数搜索与选择器训练均使用本次新生成的模型和测量，没有导入旧实验训练记录。',
              f"模型阶段：{model_run.relative_to(ROOT).as_posix()}；采用规则：{frozen['recipes']}。",
              f"搜索 {search['profile_count']} 套参数、{search['measurements']} 次测量；选择器评测 {summary['measurements']} 次。",'',
              '详细结果：[选择器评测](adaptive/report.md)。',
              '未覆盖的新结构使用默认 SCIP；默认路径上的计时波动不视为参数加速。限时未完成不视为最优证明。',
              '所有正常测量保持原 MILP、gap=0、单线程，解恢复到原模型检查。','']
        (run/'report.md').write_text('\n'.join(text),encoding='utf-8')
        progress.update(status='completed',finished_at=now(),current_stage=None)
        return run
    except BaseException as exc:
        current=progress.value.get('current_stage')
        if current:progress.stage(current,'failed',error=redact(str(exc)))
        for stage in progress.value['stages']:
            if stage['status']=='pending':progress.stage(stage['id'],'skipped',reason='upstream failure; active deployment preserved')
        progress.update(status='failed',error=redact(str(exc)),finished_at=now())
        raise
    finally:
        stop.set();thread.join(timeout=5)
        if load(lock,{}).get('pid')==os.getpid():lock.unlink(missing_ok=True)
