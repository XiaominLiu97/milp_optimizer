"""Claude Code proposes bounded changes. Only the controller measures and freezes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import math
import json
import random
import shutil
import sys
import statistics
import threading
import time
import uuid

from .agents import ClaudeBackend, redact
from .backend_tuning import score, proven, same_quality
from .exact_recipes import compile_candidate, inspect_source, proof_evidence
from .full_pipeline import ROOT, acquire_lock, atomic_json, now, replace_snapshot
from .joint_design import plan, actions, permitted, domains, evaluate, fit, failed_callback
from .scip_selector import choose_profile
from .solver_policy import POLICY_CONTRACT, compile_policy
from .storage import read_json, write_json
from .transfer_artifact import assemble_bundle, seal_bundle
from .worker import load_module


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def accelerator(bundle):
    # Historical releases have their own worker/selector implementations.
    names=('runtime_worker','scip_selector','scip_starts')
    saved={k:sys.modules.pop(k,None) for k in names}
    try:
        return load_module(bundle/'solve.py').Accelerator(bundle)
    finally:
        for k,v in saved.items():
            sys.modules.pop(k,None)
            if v is not None:sys.modules[k]=v


def feedback(rows):
    """Only qualitative aggregate signals cross the gateway."""
    return dict(tree_activity='low' if statistics.median(r['nodes'] for r in rows)<=1 else 'high',
                proofs='some_unresolved' if any(not proven(r) for r in rows) else 'all_proven_before_limit',
                dominant_cost='solve' if statistics.median(r['solve_seconds']/r['pipeline_seconds'] for r in rows)>.5 else 'setup')


ALGEBRA=[
    'Nonnegative b, binary f. When a=max(f) is only used by a<=b, replace with all f<=b and lift a=max(f), empty max zero. Preserve equality and non-copy sum branches.',
    'Nonempty binary d, min(d)=1 iff each d=1, same time index and guards. Restore the minimum.',
    'Binary d, z=max(sum(d)-n+1,0). For n>0 use 0<=z<=1, z<=each d, z>=sum(d)-n+1. Empty AND=1. Restore both original terms, selector of maximum and slacks equal to max minus each term.'
]


class Trial:
    def __init__(self,out,team,design):
        self.run=out/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
        self.run.mkdir(parents=True)
        self.team=team
        self.design=design
        self.lock=threading.RLock()
        self.rows=[]
        self.state=dict(id=self.run.name,status='running',started=now(),agents={},events=[],
                        results={},measurements=[],design=design,team=team['nodes'])
        write_json(self.run/'plan.json',design)
        write_json(self.run/'team.json',team)
        self.event('准备数据',str(self.run))

    def save(self):
        with self.lock:
            self.state['updated']=now()
            atomic_json(self.run/'state.json',self.state)
            # Classic script also supports an offline file:// dashboard.
            js=self.run.parent/'latest.js'
            temp=js.with_suffix('.tmp')
            temp.write_text('window.snapshot='+json.dumps(self.state,ensure_ascii=True,allow_nan=False)+';',encoding='utf8')
            replace_snapshot(temp,js)

    def event(self,stage,detail):
        with self.lock:
            event=dict(time=now(),stage=stage,detail=detail)
            print(stage,detail,flush=True)
            self.state['events'].append(event)
            with (self.run/'events.jsonl').open('a',encoding='utf8') as f:
                print(json.dumps(event,ensure_ascii=False),file=f)
            self.save()

    def ask(self,key,context):
        node=self.team['nodes'][key]
        wd=self.run/'agents'/key
        wd.mkdir(parents=True)
        write_json(wd/'context.json',context)
        with self.lock:
            record=dict(start=now(),status='running')
            self.state['agents'][key]=record
            self.event(node['title'],'Claude Code · 开始')
        config={**self.team['claude'],'tuning_mode':node.get('tuning_mode','parameters'),
                'prompt_override':node['prompt']+' Write summary in Chinese, at most 180 Chinese characters.'}
        try:
            reply=ClaudeBackend(config).call(node['role'],context,wd)
            if key in ('lead','review','milp','report') and reply['files']:
                raise ValueError('Advisory roles must not emit files')
            write_json(wd/'response.json',reply)
            status='approved' if reply['approve'] else 'declined'
        except Exception as exc:
            reply=dict(approve=False,summary=redact(str(exc))[:320],files=[])
            status='failed'
        with self.lock:
            record.update(status=status,finish=now(),summary=reply['summary'],risks=reply.get('risks',[]))
            self.event(node['title'],status)
        return reply

    def measure(self,stage,items,seeds,limit,variants):
        rows=[]
        total=len(items)*len(seeds)*len(variants)
        self.event(stage,f'{total} 次串行求解')
        for item in items:
            for seed in seeds:
                order=list(variants)
                random.Random(f"{item['id']}.{seed}").shuffle(order)
                for name in order:
                    prior=getattr(self,'resume_rows',{}).get((stage,item['id'],seed,name))
                    if prior is not None:
                        rows.append(prior)
                        continue
                    self.state['progress']=dict(stage=stage,done=len(rows),total=total,item=item['id'],profile=name,seed=seed)
                    self.save()
                    solver,action=variants[name]
                    kwargs={'experiment':action} if action is not None else {}
                    r,_=solver.solve(item['params'],limit,seed,warm_start='off',**kwargs)
                    r.pop('schedule',None)
                    r.update(stage=stage,instance_id=item['id'],profile=name,time_limit=limit)
                    if r['verification_errors'] or (r['objective'] is not None and not r['feasible']) or (r['status']=='optimal' and not proven(r)):
                        raise ValueError('Original verification failed: '+item['id']+' '+name)
                    if proven(r) and any(proven(b) and not same_quality(r,b) for b in rows
                                         if (b['instance_id'],b['seed'])==(item['id'],seed)):
                        raise ValueError('Different proven status or objective: '+item['id'])
                    with (self.run/'measurements.jsonl').open('a',encoding='utf8') as f:
                        print(json.dumps(r,allow_nan=False),file=f)
                    rows.append(r)
                    self.rows.append(r)
                    self.state['measurements'].append({k:v for k,v in r.items() if k not in
                        ('effective_topology','features','warm_start','verification_errors')})
                    self.state['progress']['done']=len(rows)
                    self.save()
        return rows

    def execute(self):
        from pyscipopt import Model
        probe=Model()
        version=f'{probe.getMajorVersion()}.{probe.getMinorVersion()}.{probe.getTechVersion()}'
        probe.freeProb()
        design=self.design
        run=self.run
        bundle=run/'bundle'
        project=ROOT/self.team['project']
        rules=inspect_source((project/'model.py').read_text(encoding='utf-8-sig'))['rules']
        recipes=[r['id'] for r in rules]
        facts=[dict(id=r['id'],theorem=r['theorem'],obligations=r['obligations'],evidence=proof_evidence(r)) for r in rules]
        previous=read_json(ROOT/'teams/adaptive-active.json')
        old=ROOT/previous['bundle']
        if not previous['certified'] or digest(old/'manifest.json')!=previous['manifest_sha256']:
            raise ValueError('Published comparator is not verified')
        write_json(run/'previous.json',previous)
        previous_solver=accelerator(old)
        baseline=accelerator(assemble_bundle(project,project,run/'control',[]))
        train=design['training']
        screen=train[::2]
        ref=self.measure('diagnostic',screen,[0],design['screen_limit'],{'reference':(baseline,actions({'default':{}})['reference'])})
        write_json(run/'local-proof.json',facts)
        context={'scip':version,'goal':'AllGather, minimize verified pipeline seconds at gap=0, one thread. Never relax proof.',
                 'aggregate':feedback(ref)}
        lead=self.ask('lead',context)
        if not lead['approve']:raise ValueError('Lead did not approve training')
        allowed=domains()
        shared={**context,'lead':lead,'rule':'Measured aggregate overrides lead guesses. Low tree activity alone does not identify an LP bottleneck.'}
        tasks={'milp':{'recipes':ALGEBRA},'scores':{'phase':'seed','contract':POLICY_CONTRACT},
               'root':{'allowed':allowed['root']},'tree':{'allowed':allowed['tree']}}
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs={k:pool.submit(self.ask,k,{**shared,**payload}) for k,payload in tasks.items()}
            replies={k:j.result() for k,j in jobs.items()}
        if not replies['milp']['approve']:raise ValueError('Formulation was not approved')
        profiles={'default':{},'lean':{'separating/maxroundsroot':0,'presolving/maxrounds':5}}
        if design['extended']:
            from .backend_tuning import make_plan
            profiles.update(make_plan()['profiles'])

        def admit(key,reply):
            try:
                if not reply['approve'] or len(reply['files'])!=1:raise ValueError('No single approved proposal')
                change=reply['files'][0]
                if key=='scores' and change['path']=='solver.py':
                    code=compile_policy(change['content'])
                    (run/'scores.py').write_text(code,encoding='utf8')
                    profiles[key]={}
                elif key in allowed and change['path']=='settings.json':
                    settings=json.loads(change['content'])
                    if not permitted(settings,allowed[key]):raise ValueError('Outside allowed parameter grid')
                    if settings in profiles.values():raise ValueError('Duplicate configuration')
                    profiles[key]=settings
                else:raise ValueError('Wrong proposal target')
                self.event('候选入组',key)
            except (KeyError,TypeError,ValueError) as e:
                self.event('未入组',key+' / '+str(e))

        for key in ('root','tree','scores'):admit(key,replies[key])
        review=self.ask('review',{'identities':ALGEBRA,'model_review':replies['milp'],
            'profiles':profiles,'scoring':replies['scores']['files'] if 'scores' in profiles else [],
            'scope':'Review algebra and proposed operators only. Implementation, lifting and differential checks are local and out of scope. No release approval requested.'})
        if not review['approve']:raise ValueError('Independent reviewer withheld approval')
        candidate=compile_candidate(project,run/'compiled',recipes)
        assemble_bundle(project,candidate,bundle,recipes)
        if 'scores' in profiles:shutil.copyfile(run/'scores.py',bundle/'scores.py')
        seal_bundle(bundle)
        engine=accelerator(bundle)
        def matrix(portfolio):
            return {k:(engine,a) for k,a in portfolio.items()}

        # Include a tiny differential case activating the two non-PAPER recipes.
        from .backend_tuning import instance
        check=instance('lift-and-min','Mesh',size=2,epochs=6,latency=0)
        check['params']['use_one_less_epoch']=True
        check['params']['InstanceParams']['objective_type']=2
        checked=self.measure('proof',[check],[0],5,matrix(actions({'default':{}})))
        if not all(proven(r) and r['feasible'] for r in checked):raise ValueError('Lifting check incomplete')
        screen_rows=self.measure('screen',screen,[0],design['screen_limit'],matrix(actions(profiles)))
        ranking={name:round(score([r for r in screen_rows if r['profile']==name],design['screen_limit']),5)
                 for name in actions(profiles)}
        stats=[r['policy_stats'] for r in screen_rows if r['policy_stats']]
        self.state.update(ranking=ranking,profiles=profiles)
        combined=self.ask('combine',{'lead_plan':lead,'training_order_best_first':sorted(ranking,key=ranking.get),
                 'callbacks_activated':any(s['cut_success'] or s['branch_success'] for s in stats),
                 'profiles':profiles,'allowed':allowed['combine'],'phase':'training only; candidate is compact MILP, ref is original'})
        admit('combine',combined)
        priority=(lead.get('assumptions') or [''])[0].strip().lower()
        ordered=sorted((k for k in profiles if k not in ('default','combine')),
                       key=lambda k:min(ranking['milp+'+k],ranking['ref+'+k]))
        if priority in ordered:
            ordered.remove(priority)
            ordered.insert(1,priority)
        finalists=['default']+ordered[:design['finalists']]
        if 'combine' in profiles:finalists.append('combine')
        portfolio=actions({k:profiles[k] for k in finalists})
        write_json(run/'search.json',dict(profiles=profiles,ranking=ranking,portfolio=portfolio))
        self.state['finalists']=finalists
        self.event('联合复评',', '.join(finalists))
        self.finish(engine,previous_solver,portfolio,version)

    def finish(self,engine,previous_solver,portfolio,version,training_rows=None):
        design=self.design
        run=self.run
        bundle=run/'bundle'
        def matrix(entries):
            return {k:(engine,a) for k,a in entries.items()}
        if training_rows is None:
            rows=self.measure('refine',design['training'],design['train_seeds'],design['train_limit'],matrix(portfolio))
        else:
            rows=training_rows
            with (run/'measurements.jsonl').open('x',encoding='utf8') as f:
                for r in rows:
                    print(json.dumps(r,allow_nan=False),file=f)
                    self.state['measurements'].append({k:v for k,v in r.items() if k not in
                        ('effective_topology','features','warm_start','verification_errors')})
            self.event('复用训练记录',f'{len(rows)} 条，仅使用两组训练复评矩阵')
        selector=fit(rows,design,portfolio,version)
        policy=read_json(bundle/'policy.json')
        policy.update(selector=selector,selection='joint-v2, two local training neighbors per region, cold start')
        write_json(bundle/'policy.json',policy)
        seal_bundle(bundle)
        frozen=accelerator(bundle)
        freeze=dict(manifest=digest(bundle/'manifest.json'),plan=digest(run/'plan.json'),
                    search=digest(run/'search.json'),time=now(),training_count=len(rows))
        write_json(run/'freeze.json',freeze)
        self.state['freeze']=freeze
        self.state['results']['training']=evaluate(rows,selector,training=True)
        self.event('策略冻结',freeze['manifest'][:16])
        for split in ('validation','configuration_test','topology_test'):
            held=[]
            for item in design[split]:
                params=item['params']
                vector=frozen.module.describe(params)
                from .scip_selector import scenario_features
                route=choose_profile(selector,scenario_features(vector,params))
                backend={**route,'formulation':'reference'}
                variants={**matrix({k:portfolio[k] for k in ('reference','default')}),
                    'backend':(engine,backend),'joint':(frozen,None),'previous':(previous_solver,None)}
                held+=self.measure(split,[item],design['eval_seeds'],design['eval_limit'],variants)
                self.state['results'][split]=evaluate(held,selector)
                self.save()
            if split=='validation':
                self.state['validation_passed']=gate(self.state['results'][split],design,require_gain=True)
                write_json(run/'validation-decision.json',{'time':now(),'passed':self.state['validation_passed']})
        self.event('审计','重放训练选择、检查冻结文件和评测矩阵')
        audit=verify(run)
        self.state['audit']=audit
        write_json(run/'audit.json',audit)
        def bucket(r):
            if r is None:return 'no complete pairs'
            return 'faster' if r>1.05 else ('slower' if r<.95 else 'similar')
        brief={k:{'direction':{name:bucket(x['ratio']) for name,x in v['ratios'].items()},
                  'nondefault_used':bool(v['tuned'])} for k,v in self.state['results'].items()}
        if not design.get('replication'):
            self.ask('report',dict(metrics=brief,ratio_labels='total=original/joint, increment=compact/joint, previous=v1/joint; qualitative matched proof comparisons only'))
        self.state['status']='completed'
        self.event('评测完成','已保留旧部署 · '+str(run))
        from .joint_report import export
        export(run)


def gate(result,design,require_gain=False):
    cases=result['cases']
    if not cases or any(c['regressions'] or any(c[k] is None or c[k]<1/design['max_slowdown']
                          for k in ('increment','previous')) for c in cases):
        return False
    return not require_gain or (result['tuned']>=2 and result['ratios']['increment']['ratio']>=design['min_gain']
                                and result['ratios']['previous']['ratio']>=1)


def same_route(expected,actual):
    # Replays can differ by one ULP in Linux and Windows libm. Never relax
    # the comparison for actions, parameter values, eligibility or neighbors.
    if expected.keys()!=actual.keys():return False
    return all(math.isclose(v,actual[k],rel_tol=1e-13,abs_tol=1e-15)
               if k in ('max_distance','training_neighbor_geomean') else v==actual[k]
               for k,v in expected.items())


def verify(run):
    design=read_json(run/'plan.json')
    freeze=read_json(run/'freeze.json')
    for key,path in [('manifest','bundle/manifest.json'),('plan','plan.json'),('search','search.json')]:
        if digest(run/path)!=freeze[key]:raise ValueError('Freeze mismatch '+key)
    bundle=run/'bundle'
    for path,value in read_json(bundle/'manifest.json')['sha256'].items():
        if digest(bundle/path)!=value:raise ValueError('Bundle changed')
    rows=[json.loads(line) for line in (run/'measurements.jsonl').read_text().splitlines()]
    portfolio=read_json(run/'search.json')['portfolio']
    selector=read_json(bundle/'policy.json')['selector']
    train=[r for r in rows if r['stage']=='refine']
    if fit(train,design,portfolio,selector['solver_version'])!=selector:raise ValueError('Training replay mismatch')
    if any(r['verification_errors'] or (r['objective'] is not None and not r['feasible']) for r in rows):
        raise ValueError('Invalid solution')
    from itertools import product
    verdict={}
    for split in ('validation','configuration_test','topology_test'):
        held=[r for r in rows if r['stage']==split]
        expected=set(product([i['id'] for i in design[split]],design['eval_seeds'],('reference','default','backend','joint','previous')))
        if len(held)!=len(expected) or {(r['instance_id'],r['seed'],r['profile']) for r in held}!=expected:
            raise ValueError('Holdout matrix mismatch')
        for r in held:
            if r['profile']=='joint':
                route=choose_profile(selector,r['features'])
                if (not same_route(route,r['selection']) or route['settings']!=r['settings'] or
                        r['formulation']!=route.get('formulation','candidate')):
                    raise ValueError('Invalid route')
        for item in design[split]:
            for seed in design['eval_seeds']:
                group={r['profile']:r for r in held if r['instance_id']==item['id'] and r['seed']==seed}
                if len({r['effective_topology_sha256'] for r in group.values()})!=1:
                    raise ValueError('Different effective topologies across paired arms')
                if group['backend']['settings']!=group['joint']['settings'] or group['backend']['formulation']!='reference':
                    raise ValueError('Unmatched backend ablation')
                if group['default']['settings'] or group['reference']['settings']:
                    raise ValueError('Control applied nondefault settings')
                solved=[r for r in group.values() if proven(r)]
                if solved and any(not same_quality(r,solved[0]) for r in solved):
                    raise ValueError('Holdout proof mismatch')
        verdict[split]=gate(evaluate(held,selector),design,split=='validation') and not any(failed_callback(r) for r in held if r['profile']=='joint')
    return dict(integrity=True,passed=all(verdict.values()),gates=verdict,rows=len(rows),
                optimal=sum(r['status']=='optimal' for r in rows),timeout=sum(r['status']=='timelimit' for r in rows),
                infeasible=sum(r['status']=='infeasible' for r in rows),manifest=freeze['manifest'])


def run_joint(team_path,out,extended=False):
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:
        trial=Trial(out,read_json(team_path),plan(extended))
        try:
            trial.execute()
        except BaseException as exc:
            trial.state['status']='failed'
            trial.event('运行中断',redact(str(exc))[:400])
            raise
    finally:
        lock.unlink(missing_ok=True)
