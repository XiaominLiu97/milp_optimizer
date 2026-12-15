"""Run a serial, resumable, topology-held-out offline SCIP configuration race."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import random
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.backend_tuning import make_plan,score,compare,combinations
from milp_lab.transfer_artifact import build_bundle,seal_bundle
from milp_lab.storage import read_json,write_json
from milp_lab.worker import load_module,validate_settings

ROOT=Path(__file__).resolve().parents[1]


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def report(out,summary):
    lines=['# SCIP backend 离线调优实测','',
           '固定优化后的 MILP formulation；所有组关闭热启动。比较结果仅归因于 SCIP 参数。',
           '训练 Mesh/DGX1（16 场景），验证 NDv2（4 场景），拓扑测试 DGX2（4 场景），另有 4 个训练族新配置。',
           '按拓扑族隔离，测试不参与选择；历史开发见过这些构造器，不宣称全项目盲测。',
           'gap=0、单线程、相同数值容差；限时未证最优保留为未完成，不算完成求解加速。',
           '','候选：`'+summary['challenger']+'`。部署：'+summary['deployment']+'。',
           '','| 阶段 | 完整完成场景数 | 完成场景几何平均加速 | 场景 bootstrap 95% 区间 | 场景胜率 | 未完成配对 | 通过门槛 |',
           '| --- | ---: | ---: | --- | ---: | ---: | --- |']
    for name,r in summary['comparisons'].items():
        speed=r['geomean_completed_case_speedup'];ci=r['case_bootstrap_95_interval']
        completed=sum(c['all_pairs_proven_equal'] for c in r['cases'])
        lines.append(f"| {name} | {completed}/{len(r['cases'])} | {speed:.3f}× | {ci} | {r['case_win_fraction']:.0%} | {len(r['unresolved_pairs'])} | {r['accepted']} |" if speed else
                     f"| {name} | {completed}/{len(r['cases'])} | 无 | 无 | 0 | {len(r['unresolved_pairs'])} | False |")
    for name in ('topology_test','configuration_test'):
        lines+=['',f'## {name}','', '| 场景 | 默认总秒 | 候选总秒 | 加速 | 所有种子同质量证明 |','| --- | ---: | ---: | ---: | --- |']
        for c in summary['comparisons'][name]['cases']:
            fmt=lambda v:'—' if v is None else f'{v:.3f}'
            complete=c['all_pairs_proven_equal']
            lines.append(f"| {c['id']} | {fmt(c['baseline_seconds'] if complete else None)} | {fmt(c['candidate_seconds'] if complete else None)} | {fmt(c['speedup'])} | {complete} |")
    lines+=['','时间是工作进程内的建模、配置、求解和原模型校验；不含 Python 启动和一次性加载。',
            '几何平均只包括所有种子同质量完成的场景，不能代表含超时的整个集合。未完整完成的场景不展示选择性完成时间。完成证明包含最优或不可行；验证集有一个双方均证明不可行的场景。',
            '训练筛选使用 PAR-2 惩罚未完成实例；此选择分数不是完整求解加速比。',
            '最终测试每场景 5 个新种子；区间按场景重采样，样本少时证据有限。',
            '全局候选验证失败也会作为锁定实验候选测试，但部署保留默认，不能将实验候选当作已发布策略。',
            f"离线程序累计执行耗时：{summary['offline_seconds']:.1f} 秒，测量数：{summary['measurements']}。",
            '参数参考：https://www.scipopt.org/doc/html/PARAMETERS.php；实际名称与取值已在安装的 SCIP 上预检。','']
    if (out/'schema-amendment.json').exists():
        lines+=['测试开始前修正了两个无效的 DGX2 chassis=1 输入为适配器支持的 chassis=2；修正前没有测试求解记录。候选参数、模型和训练/验证测量未变；详见 schema-amendment.json。','']
    (out/'report.md').write_text('\n'.join(lines),encoding='utf-8')


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path);p.add_argument('--source-run',type=Path,
        default=ROOT/'runs/exact-team/20261210T090503Z-58eb35c1');p.add_argument('--training-only',action='store_true');a=p.parse_args()
    out=(a.output or ROOT/'runs/backend-tuning'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')).resolve()
    out.mkdir(parents=True,exist_ok=True);started=time.perf_counter()
    plan_path=out/'plan.json'
    if not plan_path.exists():
        initial=make_plan()
        agent_settings=read_json(a.source_run/'frozen_candidate.json').get('selected_settings')
        if agent_settings and agent_settings not in initial['profiles'].values():
            initial['profiles']['agent_proposal']=validate_settings(agent_settings)
        write_json(plan_path,initial)
    plan=read_json(plan_path);bundle=out/'accelerator'
    if not bundle.exists():build_bundle(a.source_run,bundle)
    runtime=load_module(bundle/'solve.py');accelerator=runtime.Accelerator(bundle)
    from jsonschema import validate
    for split in ('training','validation','topology_test','configuration_test'):
        for item in plan[split]:validate(item['params'],accelerator.schema)
    profiles=plan['profiles'].copy()
    from pyscipopt import Model,__version__
    probe=Model();probe.hideOutput()
    for settings in profiles.values():
        validate_settings(settings);probe.resetParams()
        for k,v in settings.items():probe.setParam(k,v)
    version={'pyscipopt':__version__,'scip':f'{probe.getMajorVersion()}.{probe.getMinorVersion()}.{probe.getTechVersion()}'}
    probe.freeProb();write_json(out/'versions.json',version)
    log=out/'measurements.jsonl';rows=[json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    index={(r['stage'],r['instance_id'],r['profile'],r['seed']):r for r in rows}
    previous=read_json(out/'progress.json').get('offline_seconds',0) if (out/'progress.json').exists() else 0
    def progress(stage,**extra):
        write_json(out/'progress.json',{'stage':stage,'measurements':len(rows),'offline_seconds':previous+time.perf_counter()-started,**extra})
    def run(stage,items,names,seeds,limit):
        for item in items:
            for seed in seeds:
                order=names.copy();random.Random(f'{stage}/{item["id"]}/{seed}').shuffle(order)
                for name in order:
                    key=(stage,item['id'],name,seed)
                    if key in index:continue
                    progress(stage,current_instance=item['id'],current_profile=name,seed=seed)
                    r,_=accelerator.solve(item['params'],limit,seed,mode='optimized_cold',settings_override=profiles[name],warm_start='off')
                    r.pop('schedule',None)
                    r.update(stage=stage,instance_id=item['id'],profile=name,limit=limit)
                    with log.open('a',encoding='utf-8') as f:f.write(json.dumps(r,allow_nan=False)+'\n')
                    rows.append(r);index[key]=r
                    print(f"{len(rows)} {stage} {item['id']} {name} s{seed} {r['status']} total={r['pipeline_seconds']:.3f}",flush=True)
    def subset(stage,name):return [r for r in rows if r['stage']==stage and r['profile']==name]
    def ranking(stage,names,limit):return sorted(names,key=lambda n:(score(subset(stage,n),limit),n))
    screened=[c for c in plan['training'] if c['id'] in plan['screen_ids']]
    run('screen',screened,list(profiles),[plan['screen_seed']],plan['screen_limit'])
    ranks=ranking('screen',list(profiles),plan['screen_limit'])
    joint=combinations(ranks,profiles);profiles.update(joint)
    write_json(out/'search-space.json',profiles)
    if joint:run('screen',screened,list(joint),[plan['screen_seed']],plan['screen_limit'])
    ranks=ranking('screen',list(profiles),plan['screen_limit'])
    finalists=[n for n in ranks if n!='default'][:plan['finalist_count']]
    write_json(out/'screen-selection.json',{'ranking':[{ 'profile':n,'par2_shifted_geomean':score(subset('screen',n),plan['screen_limit'])} for n in ranks],'finalists':finalists})
    run('refine',plan['training'],['default']+finalists,plan['refine_seeds'],plan['refine_limit'])
    challenger=ranking('refine',finalists,plan['refine_limit'])[0]
    training=compare(subset('refine','default'),subset('refine',challenger),plan['gate'])
    write_json(out/'training-selection.json',{'challenger':challenger,'settings':profiles[challenger],'comparison':training,
        'selected_before_validation':True,'plan_sha256':digest(plan_path)})
    if a.training_only:
        summary={'training_only':True,'challenger':challenger,'settings':profiles[challenger],
            'comparisons':{'training':training},'measurements':len(rows),'profile_count':len(profiles),
            'offline_seconds':previous+time.perf_counter()-started,'versions':version,'holdouts_executed':False,
            'source_run':str(a.source_run.resolve())}
        write_json(out/'summary.json',summary);progress('completed');print(out/'summary.json',flush=True)
        return
    run('validation',plan['validation'],['default',challenger],plan['evaluation_seeds'],plan['evaluation_limit'])
    validation=compare(subset('validation','default'),subset('validation',challenger),plan['gate'])
    certified=training['accepted'] and validation['accepted']
    policy=read_json(bundle/'policy.json')
    policy.update(settings=profiles[challenger] if certified else {},training_groups=plan['topology_groups']['train'],
        applicability='validated_global' if certified else 'feature_envelope',
        selection='certified global SCIP profile' if certified else 'default retained; expanded search failed stability gate',
        training_gate=training,validation_gate=validation,challenger=challenger)
    # Once evaluation begins, resume verifies the same freeze instead of re-sealing.
    freeze=out/'freeze.json'
    if freeze.exists():
        frozen=read_json(freeze)
        if frozen['manifest_sha256']!=digest(bundle/'manifest.json') or frozen['challenger']!=challenger:raise RuntimeError('Freeze mismatch')
    else:
        write_json(bundle/'policy.json',policy);seal_bundle(bundle)
        write_json(freeze,{'manifest_sha256':digest(bundle/'manifest.json'),'challenger':challenger,
            'challenger_settings':profiles[challenger],'deployment_certified':certified,'before_test':True,
            'plan_sha256':digest(plan_path),'search_space_sha256':digest(out/'search-space.json')})
    for stage in ('topology_test','configuration_test'):
        run(stage,plan[stage],['default',challenger],plan['evaluation_seeds'],plan['evaluation_limit'])
    if read_json(freeze)['manifest_sha256']!=digest(bundle/'manifest.json'):raise RuntimeError('Test mutated frozen artifact')
    comparisons={'training':training,'validation':validation}
    for stage in ('topology_test','configuration_test'):comparisons[stage]=compare(subset(stage,'default'),subset(stage,challenger),plan['gate'])
    summary={'challenger':challenger,'settings':profiles[challenger],'deployment':'验证通过的全局参数' if certified else '默认参数（候选未通过稳定性门槛）',
        'certified':certified,'comparisons':comparisons,'measurements':len(rows),'offline_seconds':previous+time.perf_counter()-started,
        'profile_count':len(profiles),'manifest_unchanged':True,'versions':version}
    write_json(out/'summary.json',summary);report(out,summary);progress('completed',summary='summary.json')
    print(out/'report.md',flush=True)


if __name__=='__main__':main()
