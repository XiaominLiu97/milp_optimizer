"""Bounded SCIP-only experiment on the frozen, optimized TECCL formulation.

Every warm start is generated in this invocation, not read from evaluation answers.
Generation and original-model validation are charged to the total pipeline time.
"""
import argparse
from datetime import datetime,timezone
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.storage import read_json,write_json,fingerprint
from milp_lab.worker import build_model,load_module,controlled_parameters,verify_solution,validate_settings
from milp_lab.runner import scrubbed_environment
from milp_lab.scip_starts import offer_initial_solution

PROFILES={'default':{},'root_cuts_5':{'separating/maxroundsroot':5},
          'presolve_5':{'presolving/maxrounds':5},'rins_5':{'heuristics/rins/freq':5},'fresh_start':{},'fresh_start_5s':{}}

def run_case(request):
    from pyscipopt import Model,Eventhdlr,SCIP_EVENTTYPE
    class FirstSol(Eventhdlr):
        def eventinit(self):self.model.catchEvent(SCIP_EVENTTYPE.BESTSOLFOUND,self)
        def eventexit(self):self.model.dropEvent(SCIP_EVENTTYPE.BESTSOLFOUND,self)
        def eventexec(self,event):
            if self.first is None:self.first=self.model.getSolvingTime()
    started=time.perf_counter()
    candidate=Path(request['candidate']);reference=Path(request['reference']);params=request['params']
    seed=request['seed'];profile=request['profile'];budget=request['budget']
    mapper=load_module(candidate/'mapping.py')
    result={'seed':seed,'profile':profile,'settings':PROFILES[profile],'params':params,
            'warm_start':{'accepted':False,'reason':'cold'},'producer_seconds':0,'producer_solve_seconds':0}
    values=None
    if profile.startswith('fresh_start'):
        begin=time.perf_counter()
        producer=build_model(candidate,params)
        producer_budget=5 if profile=='fresh_start_5s' else 2
        controlled_parameters(producer,time_limit=min(producer_budget,budget),gap_limit=0,seed=seed)
        producer.setIntParam('limits/solutions',1)  # Producer only; final proof keeps the default limit.
        producer.optimize()
        result['producer_status']=str(producer.getStatus())
        result['producer_solve_seconds']=producer.getSolvingTime()
        if producer.getNSols():
            sol=producer.getBestSol()
            proposed={v.name:producer.getSolVal(sol,v) for v in producer.getVars(transformed=False)}
            objective=producer.getSolObjVal(sol,original=True)
            feasible,_,errors=verify_solution(reference,params,mapper.map_solution(params,proposed),objective,'minimize')
            result['producer_original_check']={'feasible':feasible,'errors':errors,'objective':objective}
            if feasible and not errors:values=proposed
        producer.freeProb()
        result['producer_seconds']=time.perf_counter()-begin
    before_build=time.perf_counter()
    model=build_model(candidate,params)
    result['build_seconds']=time.perf_counter()-before_build
    for name,value in validate_settings(PROFILES[profile]).items():model.setParam(name,value)
    # Keep a common total budget, including producer/build/check overhead.
    remaining=max(.001,budget-(time.perf_counter()-started))
    controlled=controlled_parameters(model,time_limit=remaining,gap_limit=0,seed=seed)
    before_offer=time.perf_counter()
    if profile.startswith('fresh_start'):result['warm_start']=offer_initial_solution(model,values)
    result['offer_seconds']=time.perf_counter()-before_offer
    timer=FirstSol();timer.first=0.0 if result['warm_start']['accepted'] else None
    model.includeEventhdlr(timer,'first_solution','Track first feasible incumbent')
    variables=model.getVars(transformed=False)
    result.update(n_vars=len(variables),n_cons=model.getNConss())
    before_solve=time.perf_counter();model.optimize()
    result.update(solve_seconds=model.getSolvingTime(),optimization_wall_seconds=time.perf_counter()-before_solve,
                  first_solution_seconds=timer.first,status=str(model.getStatus()),nodes=model.getNNodes())
    if any(model.getParam(k)!=v for k,v in controlled.items()):raise ValueError('Controlled solver setting changed')
    if model.getNSols():
        sol=model.getBestSol();objective=model.getSolObjVal(sol,original=True)
        solution={v.name:model.getSolVal(sol,v) for v in variables}
        feasible,original,errors=verify_solution(reference,params,mapper.map_solution(params,solution),objective,'minimize')
        result.update(objective=objective,original_objective=original,feasible=feasible,verification_errors=errors,gap=model.getGap())
    else:result.update(feasible=False,verification_errors=['No incumbent'],objective=None,gap=None)
    result['pipeline_seconds']=time.perf_counter()-started
    model.freeProb()
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--request',type=Path);p.add_argument('--output',type=Path)
    p.add_argument('--run',type=Path);p.add_argument('--summarize',type=Path)
    p.add_argument('--extend-start-budget',type=Path);a=p.parse_args()
    if a.extend_start_budget:
        extend_start_budget(a.extend_start_budget.resolve());return
    if a.summarize:
        summarize(a.summarize.resolve());return
    if a.request:
        write_json(a.output,run_case(read_json(a.request)));return
    run=a.run.resolve();frozen=read_json(run/'frozen_candidate.json');candidate=run/frozen['candidate']
    if fingerprint(candidate)!=frozen['candidate_sha256']:raise ValueError('Frozen candidate changed')
    out=run/('scip-options-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'));out.mkdir()
    params={'TopologyParams':{'name':'NDv2','chassis':2,'chunk_size':.0625},
            'InstanceParams':{'num_epochs':11,'num_chunks':1,'epoch_type':2,'objective_type':3,'solution_method':1,'switch_copy':True}}
    plan={'purpose':'diagnostic experiment; this known NDv2 workload is not a fresh holdout',
          'seeds':[0,1,2],'profiles':PROFILES,'params':params,'budget_seconds':30,
          'metric':'pipeline includes building, fresh start generation, checks and full gap=0 proof',
          'warm_start_source':'fresh first-feasible SCIP solve, maximum 2 or 5 seconds; never evaluation vector files',
          'candidate_sha256':fingerprint(candidate),'numerics':'controlled worker defaults for all cases; not pooled with upstream historical timings'}
    write_json(out/'plan.json',plan)
    rows=[];names=list(PROFILES)
    for seed in plan['seeds']:
        order=names[seed:]+names[:seed]
        for profile in order:
            label=f'{seed}-{profile}';request=out/f'{label}.request.json';dest=out/f'{label}.json'
            write_json(request,{'candidate':str(candidate),'reference':str(run/'reference'),
                               'params':params,'seed':seed,'profile':profile,'budget':30})
            print('START '+label,flush=True)
            with (out/f'{label}.log').open('w') as log:
                subprocess.run([sys.executable,str(Path(__file__).resolve()),'--request',str(request),'--output',str(dest)],
                    env=scrubbed_environment(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=60)
            row=read_json(dest);rows.append(row);write_json(out/'measurements.json',rows)
            print(f"DONE {label}: {row['status']} SCIP={row['solve_seconds']:.3f}s total={row['pipeline_seconds']:.3f}s start={row['warm_start']['accepted']}",flush=True)
    summarize(out)


def summarize(out):
    rows=read_json(out/'measurements.json');names=[n for n in PROFILES if any(r['profile']==n for r in rows)]
    grouped={name:[r for r in rows if r['profile']==name] for name in names}
    summary={name:{'solve_median':statistics.median(r['solve_seconds'] for r in group),
                   'pipeline_median':statistics.median(r['pipeline_seconds'] for r in group),
                   'producer_median':statistics.median(r['producer_seconds'] for r in group),
                   'start_accepted':sum(r['warm_start']['accepted'] for r in group),
                   'all_exact_valid':all(r['status']=='optimal' and r['feasible'] and not r['verification_errors'] and abs(r['objective']+177600)<1e-5 for r in group)}
             for name,group in grouped.items()}
    for value in summary.values():
        value['pipeline_speedup']=(summary['default']['pipeline_median']/value['pipeline_median']
                                  if value['all_exact_valid'] and summary['default']['all_exact_valid'] else None)
    baseline={r['seed']:r for r in grouped['default']}
    for name,value in summary.items():
        value['paired_pipeline_speedup']=(math.exp(statistics.mean(math.log(baseline[r['seed']]['pipeline_seconds']/r['pipeline_seconds'])
            for r in grouped[name])) if value['all_exact_valid'] and summary['default']['all_exact_valid'] else None)
        value['faster_scip_seeds']=sum(r['solve_seconds']<baseline[r['seed']]['solve_seconds'] for r in grouped[name])
    write_json(out/'summary.json',summary)
    lines=['# SCIP 参数与热启动诊断实验','','固定 NDv2 11 时隙 / PAPER / gap=0；三个 seed；模型保持不变。',
           '已知工作负载上的诊断实验，不是新的泛化验收。','',
           '| 配置 | SCIP 中位秒数 | 含生成/校验的总耗时 | 相对默认 | 全部精确有效 |',
           '| --- | ---: | ---: | ---: | --- |']
    for name,r in summary.items():
        speed=f"{r['pipeline_speedup']:.3f}×" if r['pipeline_speedup'] is not None else '未完成证明，不计倍数'
        lines.append(f"| {name} | {r['solve_median']:.3f} | {r['pipeline_median']:.3f} | {speed} | {r['all_exact_valid']} |")
    lines += ['']
    for name in names:
        if summary[name]['paired_pipeline_speedup'] is not None:
            lines.append(f"{name}：按相同 seed 配对的总耗时几何平均加速 {summary[name]['paired_pipeline_speedup']:.3f}×；SCIP 更快的 seed 数 {summary[name]['faster_scip_seeds']}/3。")
    for name in names:
        if name.startswith('fresh_start'):
            lines.append(f"{name}：初始解在当次生成并检查，中位耗时 {summary[name]['producer_median']:.3f} 秒；接受 {summary[name]['start_accepted']}/3。最终仍执行完整 gap=0 搜索。")
    lines += [
        '工作进程使用统一默认数值容差和线程设置；该表不能与此前使用上游配置的 2.956 秒迭代表混合计算倍数。',
        '总耗时口径：工作进程内的建模、初始解生成及校验、完整 SCIP 搜索、最终原模型校验；不含解释器启动。',
        '没有更改团队默认配置或原历史发布。对其它拓扑的适用性需要单独验证。','',
        'API：[PySCIPOpt Model](https://pyscipopt.readthedocs.io/en/latest/api/model.html)；参数：[SCIP 参数](https://www.scipopt.org/doc/html/PARAMETERS.php)。','']
    (out/'report.md').write_text('\n'.join(lines),encoding='utf-8')
    print(str(out/'report.md'),flush=True)
    print(json.dumps(summary,indent=2),flush=True)


def extend_start_budget(out):
    """Recorded exploratory follow-up, never overwrites the original raw cases."""
    rows=read_json(out/'measurements.json')
    if any(r['profile']=='fresh_start_5s' for r in rows):raise ValueError('Extension already recorded')
    write_json(out/'start-budget-extension.json',{'reason':'2-second producer did not supply starts in every seed',
        'profile':'fresh_start_5s','producer_budget_seconds':5,'seeds':[0,1,2],
        'registered_at':datetime.now(timezone.utc).isoformat(),'scope':'exploratory follow-up on same known instance'})
    for seed in (0,1,2):
        request=read_json(out/f'{seed}-fresh_start.request.json');request['profile']='fresh_start_5s'
        label=f'{seed}-fresh_start_5s';path=out/f'{label}.request.json';dest=out/f'{label}.json'
        write_json(path,request);print('START '+label,flush=True)
        with (out/f'{label}.log').open('w') as log:
            subprocess.run([sys.executable,str(Path(__file__).resolve()),'--request',str(path),'--output',str(dest)],
                env=scrubbed_environment(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=60)
        row=read_json(dest);rows.append(row);write_json(out/'measurements.json',rows)
        print(f"DONE {label}: {row['status']} SCIP={row['solve_seconds']:.3f}s total={row['pipeline_seconds']:.3f}s start={row['warm_start']['accepted']}",flush=True)
    summarize(out)

if __name__=='__main__':main()
