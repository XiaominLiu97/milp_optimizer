"""Train-only feature portfolio, calibration, topology holdouts, frozen testing."""
import argparse
from collections import Counter
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import random
import statistics
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.backend_tuning import instance,compare,proven
from milp_lab.scip_selector import fit_selector,choose_profile
from milp_lab.storage import read_json,write_json
from milp_lab.transfer_artifact import build_bundle,seal_bundle
from milp_lab.worker import load_module,validate_settings

ROOT=Path(__file__).resolve().parents[1]


def plan():
    calibration=[instance('cal-mesh-a','Mesh',size=4,epochs=11,bandwidth=1.1,latency=100),
        instance('cal-mesh-b','Mesh',size=4,epochs=13,bandwidth=.9,latency=300),
        instance('cal-dgx1-a','DGX1',chunks=2,epochs=11,bandwidth=1.2,latency=100),
        instance('cal-dgx1-b','DGX1',chunks=2,epochs=11,bandwidth=1.35,latency=150),
        instance('cal-mesh-unsupported','Mesh',size=2,epochs=9,bandwidth=1.25,latency=450),
        instance('cal-dgx1-fast','DGX1',epochs=9,bandwidth=1.1,latency=80)]
    validation=[instance('val-ndv2-a','NDv2',epochs=9,bandwidth=1.1,latency=120),
        instance('val-ndv2-b','NDv2',size=2,epochs=11,bandwidth=1.12,latency=140),
        instance('val-ndv2-c','NDv2',size=2,epochs=12,bandwidth=1.3,latency=650),
        instance('val-ndv2-d','NDv2',chunks=2,epochs=11,bandwidth=1.4,latency=450)]
    topology=[instance('test-dgx2-a','DGX2',size=2,epochs=10,bandwidth=.95,latency=250),
        instance('test-dgx2-b','DGX2',size=2,epochs=11,bandwidth=1.15,latency=150),
        instance('test-dgx2-c','DGX2',size=2,epochs=12,bandwidth=1.4,latency=750),
        instance('test-dgx2-d','DGX2',size=2,chunks=2,epochs=10,bandwidth=1.7,latency=900)]
    configuration=[instance('config-mesh-a','Mesh',size=4,epochs=12,bandwidth=1.15,latency=80),
        instance('config-mesh-b','Mesh',size=4,epochs=12,bandwidth=.85,latency=350),
        instance('config-mesh-c','Mesh',size=4,epochs=13,bandwidth=1.05,latency=250),
        instance('config-mesh-outside','Mesh',size=4,epochs=13,bandwidth=1.4,latency=300),
        instance('config-dgx1-a','DGX1',chunks=2,epochs=11,bandwidth=1.25,latency=120),
        instance('config-dgx1-b','DGX1',chunks=2,epochs=11,bandwidth=1.4,latency=180),
        instance('config-dgx1-outside','DGX1',chunks=2,epochs=13,bandwidth=1.8,latency=450),
        instance('config-mesh-small','Mesh',size=2,chunks=2,epochs=12,bandwidth=1.05,latency=220)]
    return {'version':1,'calibration':calibration,'validation':validation,'topology_test':topology,'configuration_test':configuration,
        'topology_groups':{'training':['Mesh','DGX1'],'calibration':['Mesh','DGX1'],'validation':['NDv2'],'test':['DGX2']},
        'calibration_seeds':[101,103,107],'evaluation_seeds':[113,127,139,151,163],'time_limit':20,
        'gap':0,'threads':1,'warm_start':'off',
        'calibration_gate':{'minimum_selected_cases':2,'minimum_speedup':1.10,'maximum_case_slowdown':1.25},
        'validation_gate':{'maximum_case_slowdown':1.25,'minimum_speedup':.95,'minimum_completed_cases':2},
        'selection_rule':'Fixed two-neighbor selector fitted only to 16 training cases; thresholds fixed before calibration. Calibration/validation only enable or disable, never change profiles or rules.',
        'scope':'New input configurations; topology holdout within this experiment. All topology constructors were seen during historical development. Fallback coverage is not topology speedup.'}


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def summarize(rows,stage):
    b=[r for r in rows if r['stage']==stage and r['arm']=='default']
    a=[r for r in rows if r['stage']==stage and r['arm']=='adaptive']
    result=compare(b,a)
    result.update(selected_calls=sum(bool(r['settings']) for r in a),total_calls=len(a),
                  selected_cases=sorted({r['instance_id'] for r in a if r['settings']}),
                  reasons=dict(Counter(r['policy_reason'] for r in a)),
                  statuses={arm:dict(Counter(r['status'] for r in rows if r['stage']==stage and r['arm']==arm)) for arm in ('default','adaptive')},
                  median_selection_ms=1000*statistics.median(r['selection_seconds'] for r in a))
    result['proof_regressions']=[(x['instance_id'],x['seed']) for x,y in
        ((x,next(r for r in a if r['instance_id']==x['instance_id'] and r['seed']==x['seed'])) for x in b)
        if proven(x) and not proven(y)]
    return result


def calibration_gate(result,limits):
    selected=[c for c in result['cases'] if c['id'] in result['selected_cases']]
    import math
    speed=math.exp(statistics.mean(math.log(c['speedup']) for c in selected)) if selected and all(c['speedup'] for c in selected) else None
    return {'accepted':bool(len(selected)>=limits['minimum_selected_cases'] and speed and speed>=limits['minimum_speedup']
        and all(c['speedup']>=1/limits['maximum_case_slowdown'] for c in selected) and not result['quality_mismatches'] and not result['proof_regressions']),
        'selected_case_speedup':speed,'selected_cases':len(selected)}


def validation_gate(result,limits):
    selected=[c for c in result['cases'] if c['id'] in result['selected_cases']]
    complete=sum(c['all_pairs_proven_equal'] for c in result['cases'])
    # Identical-default fallback is a dispatch check, not evidence of transfer gain.
    return {'accepted':bool(not result['quality_mismatches'] and not result['proof_regressions'] and complete>=limits['minimum_completed_cases']
        and all(c['speedup'] and c['speedup']>=1/limits['maximum_case_slowdown'] for c in selected)
        and (not selected or result['geomean_completed_case_speedup']>=limits['minimum_speedup'])),
        'nondefault_validation_cases':len(selected),'scope':'fallback safety only' if not selected else 'selected profiles tested'}


def report(root,summary):
    source=read_json(root/'source-training.json')
    lines=['# 按特征选择 SCIP 参数：实测报告','',
        f"训练来源：{source['source']}，只导入 refine 阶段的 {source['training_rows']} 条 Mesh/DGX1 训练记录；未导入验证/测试标签。",
        '新配置校准 6 场景 × 3 种子；NDv2 验证 4 场景、DGX2 测试 4 场景、新参数测试 8 场景，各 5 种子。',
        '固定 MILP、gap=0、单线程、同种子、关闭热启动；每个最终可行解恢复到原模型校验。',
        '',f"校准通过：{summary['calibration_gate']['accepted']}；验证通过：{summary['validation_gate']['accepted']}；发布资格：{summary['certified']}。",' ',
        '| 集合 | 非默认选择次数 | 完整场景 | 完整场景速度比 | 未完成配对 | 默认已完成而选择器未完成 |',
        '| --- | ---: | ---: | ---: | ---: | ---: |']
    for stage,s in summary['comparisons'].items():
        speed=s['geomean_completed_case_speedup'];speed='—' if speed is None else f'{speed:.3f}×'
        lines.append(f"| {stage} | {s['selected_calls']}/{s['total_calls']} | {sum(c['all_pairs_proven_equal'] for c in s['cases'])}/{len(s['cases'])} | {speed} | {len(s['unresolved_pairs'])} | {len(s['proof_regressions'])} |")
    for stage in ('topology_test','configuration_test'):
        lines+=['',f'## {stage}','','| 场景 | 路由 | 默认总秒 | 自动选择总秒 | 速度比 |','| --- | --- | ---: | ---: | ---: |']
        for c in summary['comparisons'][stage]['cases']:
            fmt=lambda v:'—' if v is None else f'{v:.3f}'
            complete=c['all_pairs_proven_equal'];selected=c['id'] in summary['comparisons'][stage]['selected_cases']
            lines.append(f"| {c['id']} | {'非默认参数' if selected else '回退默认'} | {fmt(c['baseline_seconds'] if complete else None)} | {fmt(c['candidate_seconds'] if complete else None)} | {fmt(c['speedup'])} |")
    lines+=['','速度比为工作进程内总时间（包括特征提取、选择、建模、SCIP 和原模型校验），不含解释器与一次性包加载。',
        '仅所有种子同质量完成的场景计算速度比；完成包含最优和不可行证明。回退默认的计时差异不能解释成算法加速。',
        '两个相近训练场景都有一致收益才允许非默认参数；未知结构、超出局部范围、语义变化、SCIP 版本不匹配均回退。',
        'NDv2/DGX2 若全部回退，只证明回退路径可用，不构成跨拓扑参数加速证据。',
        f"当前评测 {summary['measurements']} 次，程序累计 {summary['offline_seconds']:.1f} 秒；参数训练成本另见 source-training.json。",'']
    (root/'report.md').write_text('\n'.join(lines),encoding='utf-8')


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=ROOT/'runs/adaptive-backend/v1')
    p.add_argument('--training-run',type=Path,default=ROOT/'runs/backend-tuning/expanded-v1')
    p.add_argument('--source-run',type=Path,default=ROOT/'runs/exact-team/20261210T090503Z-58eb35c1')
    a=p.parse_args()
    root=a.output.resolve();root.mkdir(parents=True,exist_ok=True);started=time.perf_counter()
    if not (root/'plan.json').exists():write_json(root/'plan.json',plan())
    protocol=read_json(root/'plan.json');source=a.training_run.resolve()
    if not (root/'training.json').exists():
        training=[json.loads(line) for line in (source/'measurements.jsonl').read_text().splitlines() if json.loads(line)['stage']=='refine']
        training_instances=read_json(source/'plan.json')['training']
        profiles={n:v for n,v in read_json(source/'search-space.json').items() if n in {r['profile'] for r in training}}
        write_json(root/'training.json',{'rows':training,'instances':training_instances,'profiles':profiles})
        write_json(root/'source-training.json',{'source':str(source),'source_measurements_sha256':digest(source/'measurements.jsonl'),
            'imported_stage':'refine','training_rows':len(training),'excluded_stages':['screen','validation','topology_test','configuration_test'],
            'historical_total_search_seconds':read_json(source/'summary.json')['offline_seconds']})
    data=read_json(root/'training.json');selector=fit_selector(data['rows'],data['instances'],data['profiles'])
    from pyscipopt import Model
    probe=Model();probe.hideOutput();version=f'{probe.getMajorVersion()}.{probe.getMinorVersion()}.{probe.getTechVersion()}'
    for settings in data['profiles'].values():
        validate_settings(settings);probe.resetParams()
        for k,v in settings.items():probe.setParam(k,v)
    probe.freeProb();selector['solver_version']=version
    if (root/'selector.json').exists():
        if read_json(root/'selector.json')!=selector:raise ValueError('Training or selector changed after freeze')
    else:write_json(root/'selector.json',selector)
    bundle=root/'accelerator'
    if not bundle.exists():
        build_bundle(a.source_run,bundle)
        policy=read_json(bundle/'policy.json');policy.update(selector=selector,settings={},selection='feature-conditioned offline portfolio',training_groups=['Mesh','DGX1'])
        write_json(bundle/'policy.json',policy);seal_bundle(bundle)
        write_json(root/'freeze.json',{'manifest_sha256':digest(bundle/'manifest.json'),'selector_sha256':digest(root/'selector.json'),
            'training_sha256':digest(root/'training.json'),'plan_sha256':digest(root/'plan.json'),'before_calibration_and_all_holdouts':True})
    frozen=read_json(root/'freeze.json')
    for file,key in [('selector.json','selector_sha256'),('training.json','training_sha256'),('plan.json','plan_sha256')]:
        if digest(root/file)!=frozen[key]:raise ValueError('Frozen experiment changed: '+file)
    if digest(bundle/'manifest.json')!=frozen['manifest_sha256']:raise ValueError('Frozen bundle changed')
    runtime=load_module(bundle/'solve.py');accelerator=runtime.Accelerator(bundle)
    from jsonschema import validate
    all_inputs=data['instances']+sum((protocol[s] for s in ('calibration','validation','topology_test','configuration_test')),[])
    for item in all_inputs:validate(item['params'],accelerator.schema)
    fingerprints=[json.dumps(c['params'],sort_keys=True) for c in all_inputs]
    if len(fingerprints)!=len(set(fingerprints)):raise ValueError('Overlapping input configurations')
    # Save feature-only decisions BEFORE any new timing labels exist.
    if not (root/'routing-plan.json').exists():
        routing={c['id']:choose_profile(selector,runtime.features(accelerator.module.describe(c['params']),c['params'])) for c in all_inputs}
        write_json(root/'routing-plan.json',routing)
    log=root/'measurements.jsonl';rows=[json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    keys={(r['stage'],r['instance_id'],r['arm'],r['seed']) for r in rows}
    previous=read_json(root/'progress.json').get('offline_seconds',0) if (root/'progress.json').exists() else 0
    def progress(stage,**kw):write_json(root/'progress.json',{'stage':stage,'measurements':len(rows),'offline_seconds':previous+time.perf_counter()-started,**kw})
    for stage in ('calibration','validation','topology_test','configuration_test'):
        seeds=protocol['calibration_seeds'] if stage=='calibration' else protocol['evaluation_seeds']
        for item in protocol[stage]:
            for seed in seeds:
                arms=['default','adaptive'];random.Random(f'{stage}/{item["id"]}/{seed}').shuffle(arms)
                for arm in arms:
                    key=(stage,item['id'],arm,seed)
                    if key in keys:continue
                    progress(stage,current_instance=item['id'],current_profile=arm,seed=seed)
                    result,_=accelerator.solve(item['params'],protocol['time_limit'],seed,
                        mode='accelerated' if arm=='adaptive' else 'optimized_cold',warm_start='off')
                    result.pop('schedule',None);result.update(stage=stage,instance_id=item['id'],arm=arm)
                    with log.open('a',encoding='utf-8') as f:f.write(json.dumps(result,allow_nan=False)+'\n')
                    rows.append(result);keys.add(key)
                    print(f"{len(rows)} {stage} {item['id']} {arm} {result['selection']['profile']} {result['status']} {result['pipeline_seconds']:.3f}s",flush=True)
        current=summarize(rows,stage);write_json(root/(stage+'-summary.json'),current)
        if stage=='calibration':write_json(root/'calibration-gate.json',calibration_gate(current,protocol['calibration_gate']))
        if stage=='validation':
            valgate=validation_gate(current,protocol['validation_gate']);write_json(root/'validation-gate.json',valgate)
            write_json(root/'release-before-test.json',{'certified':read_json(root/'calibration-gate.json')['accepted'] and valgate['accepted'],
                'manifest_sha256':frozen['manifest_sha256'],'before_tests':True})
    summary={'kind':'adaptive','challenger':'feature_selector','certified':read_json(root/'release-before-test.json')['certified'],
        'calibration_gate':read_json(root/'calibration-gate.json'),'validation_gate':read_json(root/'validation-gate.json'),
        'comparisons':{s:summarize(rows,s) for s in ('calibration','validation','topology_test','configuration_test')},
        'measurements':len(rows),'offline_seconds':previous+time.perf_counter()-started}
    summary['deployment']='按特征选择参数（未知场景回退）' if summary['certified'] else '实验选择器未获发布资格'
    if digest(bundle/'manifest.json')!=frozen['manifest_sha256']:raise ValueError('Test mutated artifact')
    write_json(root/'summary.json',summary);report(root,summary);progress('completed');print(root/'report.md',flush=True)


if __name__=='__main__':main()
