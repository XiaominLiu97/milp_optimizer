"""Bounded expert-distillation workflow. Models decide; a compiler implements.

Only training information reaches decision agents. Final test never feeds another
proposal. A failed specialist does not cancel independent specialists.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
import threading
import uuid

from .agents import ClaudeBackend
from .dataset_split import validate_protocol
from .evaluation import compare, target_met
from .exact_recipes import inspect_source, compile_candidate, mapping_source, proof_evidence, CATALOG
from .exporter import export_bundle
from .runner import run_instance
from .storage import copy_candidate, fingerprint, write_json, apply_proposal


def decision(result):
    if result.get('files'):
        raise ValueError('Recipe decisions must not contain generated files')
    return result.get('approve') is True


def metrics(rows):
    keys=('instance_id','seed','status','feasible','objective','objective_sense','gap',
          'solve_time','wall_time','process_wall_time','n_vars','n_conss','nodes','error','verification_errors')
    return [{k:r[k] for k in keys if k in r} for r in rows]


def optimize_recipes(project, config, output_root, team, backend=None, *, training_only=False, on_run=None):
    from .orchestrator import load_project
    project=Path(project).resolve()
    instances=load_project(project)
    protocol=validate_protocol(project,instances)
    data=inspect_source((project/'model.py').read_text(encoding='utf-8-sig'))
    nodes={n['id']:n for n in team['nodes'] if n['enabled']}
    required={'diagnostic','verifier','scip_parameters','reporter'} | {r['id'] for r in data['rules']}
    if set(nodes)!=required:
        raise ValueError('Recipe workflow requires its seven declared nodes')
    run=Path(output_root).resolve()/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8])
    run.mkdir(parents=True)
    if on_run:on_run(run)
    snapshot=run/'workflow-source'
    snapshot.mkdir()
    for source in (Path(__file__),Path(__file__).with_name('exact_recipes.py'),CATALOG):
        shutil.copyfile(source,snapshot/source.name)
    reference=copy_candidate(project,run/'reference')
    original_hash=fingerprint(reference)
    for name,value in [('config',config),('team',team),('instances',instances),('split_protocol',protocol),
                       ('environment',{'backend':'claude_code' if backend is None else 'custom',
                         'platform':platform.platform(),'reference_sha256':original_hash,'workflow':'exact_recipes_v1'})]:
        write_json(run/f'{name}.json',value)
    lock=threading.Lock()
    history=[]
    transport_retried=set()

    def event(kind,**payload):
        with lock:
            with (run/'events.jsonl').open('a',encoding='utf-8') as f:
                f.write(json.dumps({'timestamp':datetime.now(timezone.utc).isoformat(),'kind':kind,**payload},ensure_ascii=False)+'\n')
            print(f"[{kind}] {payload.get('name',payload.get('message',''))}",flush=True)

    def ask(name,context,attempt='decision'):
        node=nodes[name]
        wd=run/'workspaces'/name/attempt
        wd.mkdir(parents=True)
        model=node['model'] or config['claude']['model']
        write_json(wd/'context.json',context)
        write_json(wd/'invocation.json',{'node_id':name,'role':node['role'],'model':model,
                   'backend':'claude_code' if backend is None else 'custom','skills':[]})
        event('agent_started',name=name,node_id=name,role=node['role'],model=model)
        try:
            caller=backend or ClaudeBackend({**config['claude'],'model':model,'prompt_override':node['prompt'],'skills':[]})
            result=caller.call(node['role'],context,wd)
            if name!='scip_parameters':decision(result)
            write_json(wd/'response.json',result)
            event('agent_completed',name=name,node_id=name,role=node['role'])
            return result
        except Exception as exc:
            result={'summary':str(exc),'files':[],'assumptions':[],'risks':[str(exc)],'approve':False}
            write_json(wd/'controller_error.json',result)
            event('agent_failed',name=name,node_id=name,message=str(exc))
            transient=any(token in str(exc).lower() for token in ('econnreset','connection dropped','connection reset','502','503','504'))
            if transient and name not in transport_retried:
                transport_retried.add(name)
                event('transport_retry',name=name,node_id=name,message='一次网关连接故障重试；保留失败调用记录')
                return ask(name,context,attempt+'-transport_retry')
            return result

    def bench(candidate,split,label):
        rows=[]
        for item in instances[split]:
            for seed in config['seeds']:
                event('baseline_solve' if label=='baseline' else 'candidate_solve',name=label,
                      split=split,message=f"{item['id']} seed={seed}",stage='start')
                row=run_instance(candidate,reference,item['params'],time_limit=config['time_limit'],
                    gap_limit=config['gap_limit'],seed=seed,log_path=run/'measurements'/f'{label}-{split}-{len(rows)}.scip.log')
                row.update(instance_id=item['id'],seed=seed)
                rows.append(row)
                if fingerprint(reference)!=original_hash:raise RuntimeError('Reference mutated')
        write_json(run/'measurements'/f'{label}-{split}.json',rows)
        return rows

    def record(row):
        history.append(row)
        write_json(run/'history.json',history)
        event('candidate',name=row['name'],node_id=row['node_id'],result=row)

    def correctness(before,after):
        # For exact transformations, speed selection is a separate operation.
        gate=compare(before,after,{**config,'min_speedup':0,'max_slowdown':1e9})
        return gate['eligible']

    base_train=bench(reference,'train','baseline')
    if any(not target_met(r,config['gap_limit']) for r in base_train):
        raise RuntimeError('Reference training did not establish exact targets')
    cards=data['rules']
    facts={'source_binding':'full reference SHA256 and per-method AST verified by controller',
        'binary_variables':['flow','buffer','total_demand'],
        'continuous_auxiliaries':['aux_var','aux_var_switch_gpu','aux_var_obj1','aux_var_obj2'],
        'auxiliary_consumers':'max aux only in node_constraint_helper; aux_var_switch_gpu only in use_one_less_epoch; objective aux only in objective_formulation',
        'parameter_contract':'original constructors unchanged; switch indices come from describe(params), not topology name guesses',
        'provenance':data.get('provenance','Prior expert transformations; no independent-discovery claim')}
    diagnostic=ask('diagnostic',{'cards':cards,'facts':facts,'instances':instances['train'],'measurements':metrics(base_train)})
    def specialist(card):
        context={'card':card,'facts':facts,'checked_evidence':proof_evidence(card),
             'instances':instances['train'],'mapping_source':mapping_source([card['id']])}
        # Diagnostic text is informative only: do not cascade its unverified claims.
        result=ask(card['id'],context)
        if not decision(result):
            result=ask(card['id'],{**context,'previous_review':result,
                'recheck_request':'Check the alleged counterexample numerically against the supplied branch table and actual source. If it is a real violation, keep approve=false. Never relax a gate to force acceptance.'},'counterexample_check')
        return card['id'],result
    with ThreadPoolExecutor(max_workers=config['parallel_agents']) as pool:
        results=dict(pool.map(specialist,cards))
    approved=[c['id'] for c in cards if decision(results[c['id']])]
    for name,result in results.items():
        record({'name':name,'node_id':name,'status':'recipe_approved' if result['approve'] else 'proposal_rejected',
                'approve':result['approve'],'proposal_summary':result['summary'],'selected':False})
    candidate=compile_candidate(reference,run/'candidates'/'compiled',approved)
    event('recipes_compiled',name='compiled',recipes=approved,message='模型决定采用哪些规则；程序生成代码及映射')
    rows=bench(candidate,'train','compiled')
    valid=bool(approved) and correctness(base_train,rows)
    tune=ask('scip_parameters',{'selected_recipes':approved,'measurements':metrics(rows),
          'reference_measurements':metrics(base_train),'instances':instances['train'],
          'current_settings':(candidate/'settings.json').read_text(encoding='utf-8')})
    selected_settings=None
    if tune['approve'] and tune['files'] and valid:
        try:
            if len(tune['files'])!=1 or tune['files'][0]['path']!='settings.json':raise ValueError('Only one settings experiment allowed')
            settings=json.loads(tune['files'][0]['content'])
            if len(settings)>2:raise ValueError('At most two SCIP parameter edits')
            tuned=apply_proposal(candidate,run/'candidates'/'tuned','tuning',tune)
            tuned_rows=bench(tuned,'train','tuned')
            gate=compare(rows,tuned_rows,config)
            record({'name':'tuned','node_id':'scip_parameters','status':'evaluated','train':gate,'selected':gate['eligible']})
            if gate['eligible']:candidate,rows,selected_settings=tuned,tuned_rows,settings
        except Exception as exc:
            record({'name':'tuned','node_id':'scip_parameters','status':'candidate_failed','error':str(exc)})
    else:
        record({'name':'scip_defaults','node_id':'scip_parameters','status':'no_change','proposal_summary':tune['summary']})
    review=ask('verifier',{'cards':[c for c in cards if c['id'] in approved],'facts':facts,
        'checked_evidence':{c['id']:proof_evidence(c) for c in cards if c['id'] in approved},
        'mapping_source':mapping_source(approved),'selected_settings':selected_settings,
        'measurements':metrics(rows),'reference_measurements':metrics(base_train),
        'mechanical_checks':{'source_binding':True,'training_original_feasibility_and_objective':valid},
        'instances':instances['train']})
    valid=valid and decision(review)
    if training_only:
        # The parent pipeline owns ALL calibration, validation and test timing.
        # A rejected transformation falls back to the verified original model.
        chosen=candidate if valid else copy_candidate(reference,run/'candidates'/'baseline_fallback')
        frozen={'candidate':str(chosen.relative_to(run)),'recipes':approved if valid else [],
            'exact_training_passed':True,'candidate_sha256':fingerprint(chosen),
            'selected_settings':selected_settings if valid else None,'training_only':True,
            'formulation_accepted':valid,'selection_frozen_at':datetime.now(timezone.utc).isoformat()}
        write_json(run/'frozen_candidate.json',frozen)
        release={'selected':'compiled' if valid else 'baseline','selection_before_holdout':'deferred_to_pipeline',
            'improved':False,'formulation_accepted':valid,'training_only':True,'holdouts_executed':False,
            'backend':'claude_code' if backend is None else 'custom','workflow':'exact_recipes_v1',
            'recipes':frozen['recipes'],'scope':'Training correctness only; no deployment performance claim'}
        write_json(run/'release.json',release)
        event('complete',name=str(run),message='MILP 训练阶段完成；完整流程接管校准、验证、测试和发布')
        return run
    base_val=bench(reference,'validation','baseline')
    val=bench(candidate,'validation','compiled') if valid else []
    validation_gate=compare(base_val,val,config)
    # Keep a valid distilled candidate for expert comparison even when small
    # held-out topologies do not meet the general-purpose speed selection gate.
    frozen={'candidate':str(candidate.relative_to(run)),'recipes':approved,'exact_training_passed':valid,
            'candidate_sha256':fingerprint(candidate),'selected_settings':selected_settings,
            'validation':validation_gate,'selection_frozen_at':datetime.now(timezone.utc).isoformat()}
    write_json(run/'frozen_candidate.json',frozen)
    name='compiled' if valid and validation_gate['eligible'] else 'baseline'
    record({'name':'compiled','node_id':'max_projection','status':'evaluated','selected':name=='compiled',
            'train':compare(base_train,rows,config),'validation':validation_gate,'review':review['summary'],
            'review_approve':review['approve'],'recipes':approved})
    event('holdout',name=name)
    base_test=bench(reference,'test','baseline')
    test=bench(candidate,'test','compiled') if valid else []
    final_gate=compare(base_test,test,config)
    chosen=candidate if name=='compiled' and final_gate['eligible'] else reference
    release={'selected':'compiled' if chosen==candidate else 'baseline','selection_before_holdout':name,
        'improved':chosen==candidate,'holdout':final_gate,'backend':'claude_code' if backend is None else 'custom',
        'workflow':'exact_recipes_v1','team_name':team['name'],'recipes':approved,
        'code_author':'deterministic compiler of prior expert templates; agents select and review',
        'candidate_sha256':fingerprint(chosen),'reference_sha256':original_hash,'dataset_split':protocol,
        'assurance':'source-bound templates plus finite checks, not formal verification',
        'test_reuse':'Existing frozen split reused; not a fresh unseen test campaign',
        'rounds_requested':1,'rounds_completed':1,'stop_reason':'completed_recipes'}
    release['agent_report']=ask('reporter',{'release':release,'history':history})['summary']
    write_json(run/'release.json',release)
    export_bundle(chosen,reference,run/'bundle',release)
    (run/'report.md').write_text('# Distilled TECCL team\n\n'+release['agent_report']+'\n',encoding='utf-8')
    event('complete',name=str(run))
    return run
