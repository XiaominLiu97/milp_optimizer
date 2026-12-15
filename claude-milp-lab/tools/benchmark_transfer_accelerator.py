"""Offline training -> freeze -> new configurations and held-out topology tests."""
import argparse
import copy
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.transfer_artifact import build_bundle,seal_bundle
from milp_lab.storage import read_json,write_json
from milp_lab.worker import load_module

ROOT=Path(__file__).resolve().parents[1]

def case(identifier,top='Mesh',h=10,**overrides):
    topo={'name':top,'chassis':2 if top=='DGX2' else 1,'chunk_size':.0625,'side_length':3,'latency_us':20}
    topo.update(overrides)
    return {'id':identifier,'params':{'TopologyParams':topo,
        'InstanceParams':{'num_chunks':1,'num_epochs':h,'objective_type':3,'solution_method':1,
            'epoch_type':3,'epoch_duration':.001 if top=='Mesh' else .0025 if top=='DGX1' else .005}}}

def main():
    p=argparse.ArgumentParser();p.add_argument('--source-run',type=Path,required=True);a=p.parse_args()
    out=ROOT/'runs/transfer-generalization'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');out.mkdir(parents=True)
    train=[case('train-mesh'),case('train-dgx1','DGX1',h=8)]
    validation=[case('validation-ndv2','NDv2',h=10)]
    config_test=[case('mesh-more-bandwidth',bandwidth_scale=1.5),case('mesh-more-latency',latency_us=250),
                 case('mesh-different-size',side_length=2),case('dgx1-link-change','DGX1',h=8,
                    link_overrides=[{'src':0,'dst':1,'latency_us':500,'bandwidth_GBps':60}])]
    topology_test=[case('dgx2-new-family-and-latency','DGX2',h=8,latency_us=600,bandwidth_scale=1.1),
                   case('dgx2-feasible-new-config','DGX2',h=10,latency_us=200,bandwidth_scale=1.1)]
    plan={'training':train,'validation':validation,'configuration_test':config_test,'topology_test':topology_test,
        'topology_groups':{'train':['Mesh','DGX1'],'validation':['NDv2'],'test':['DGX2']},
        'seeds':[0,1,2],'time_limit':12,'gap':0,'parameter_candidates':[{}, {'heuristics/rins/freq':5}],
        'test_bank_read_only':True,'profile_threshold':1.10,
        'claim_scope':'configuration tests may share a family; topology test family is disjoint within this experiment; families/code were visible in prior development'}
    write_json(out/'plan.json',plan)
    bundle=build_bundle(a.source_run,out/'accelerator');runtime=load_module(bundle/'solve.py');accelerator=runtime.Accelerator(bundle)
    rows=[];bank=[]
    def solve(item,split,mode,seed,settings=None,label=None,warm_start='auto'):
        print(f"START {split} {item['id']} {label or mode} seed={seed}",flush=True)
        result,entry=accelerator.solve(item['params'],12,seed,mode=mode,settings_override=settings,warm_start=warm_start)
        result.update(instance_id=item['id'],split=split,variant=label or mode)
        # Runtime returns useful schedules; keep benchmark table compact.
        result.pop('schedule',None);rows.append(result);write_json(out/'measurements.json',rows)
        print(f"DONE {result['status']} SCIP={result['solve_seconds']:.3f}s total={result['pipeline_seconds']:.3f}s start={result['warm_start']['accepted']}",flush=True)
        return result,entry
    default=[];tuned=[]
    for item in train:
        for seed in plan['seeds']:
            b,entry=solve(item,'training','optimized_cold',seed,label='default')
            t,_=solve(item,'training','optimized_cold',seed,{'heuristics/rins/freq':5},'rins_5')
            default.append(b);tuned.append(t)
            if seed==0 and entry:bank.append(entry)
    def gate(base,candidate):
        valid=all(b['status']==c['status']=='optimal' and c['feasible'] and not c['verification_errors']
            and abs(b['objective']-c['objective'])<1e-5 for b,c in zip(base,candidate))
        speed=math.exp(statistics.mean(math.log(b['pipeline_seconds']/c['pipeline_seconds']) for b,c in zip(base,candidate))) if valid else None
        return {'valid':valid,'speedup':speed,'accepted':valid and speed>=1.10 and
                all(c['pipeline_seconds']<=2*b['pipeline_seconds'] for b,c in zip(base,candidate))}
    train_gate=gate(default,tuned);validation_gate=None;selected={}
    if train_gate['accepted']:
        b=[];c=[]
        for item in validation:
            for seed in plan['seeds']:
                before,_=solve(item,'validation','optimized_cold',seed,label='default')
                after,_=solve(item,'validation','optimized_cold',seed,{'heuristics/rins/freq':5},'rins_5')
                b.append(before);c.append(after)
        validation_gate=gate(b,c)
        if validation_gate['accepted']:selected={'heuristics/rins/freq':5}
    envelope={k:[min(r['features'][k] for r in default),max(r['features'][k] for r in default)] for k in default[0]['features']}
    policy=read_json(bundle/'policy.json');policy.update(settings=selected,feature_envelope=envelope,
        warm_start_min_source_seconds=max(.25,5*statistics.median(r['preparation_seconds'] for r in default)),
        training_groups=plan['topology_groups']['train'],training_gate=train_gate,validation_gate=validation_gate,
        selection='certified offline profile' if selected else 'default retained; no profile passed offline selection')
    write_json(bundle/'policy.json',policy);write_json(bundle/'schedule-bank.json',{'version':1,'entries':bank})
    seal_bundle(bundle)
    frozen_hash=hashlib.sha256((bundle/'manifest.json').read_bytes()).hexdigest()
    write_json(out/'freeze.json',{'manifest_sha256':frozen_hash,'bank_source_ids':[e['id'] for e in bank],
                               'policy':policy,'before_test':True})
    accelerator=runtime.Accelerator(bundle)
    for split,items in [('configuration_test',config_test),('topology_validation',validation),('topology_test',topology_test)]:
        for item in items:
            for seed in plan['seeds']:
                # Alternate controls and accelerated model; all SCIP calls serial.
                modes=['original','optimized_cold','accelerated'] if seed%2==0 else ['accelerated','optimized_cold','original']
                for mode in modes:solve(item,split,mode,seed)
                if split=='configuration_test':solve(item,split,'accelerated',seed,label='forced_reuse',warm_start='always')
    if hashlib.sha256((bundle/'manifest.json').read_bytes()).hexdigest()!=frozen_hash:raise RuntimeError('Frozen artifact mutated')
    summaries=[]
    for item in config_test+validation+topology_test:
        group={mode:[r for r in rows if r['instance_id']==item['id'] and r['variant']==mode]
               for mode in ('original','optimized_cold','accelerated')}
        valid=all(r['status']=='optimal' and r['feasible'] and not r['verification_errors'] for values in group.values() for r in values)
        equal=valid and max(r['objective'] for values in group.values() for r in values)-min(r['objective'] for values in group.values() for r in values)<1e-5
        infeasible=all(r['status']=='infeasible' for values in group.values() for r in values)
        medians={m:statistics.median(r['pipeline_seconds'] for r in values) for m,values in group.items()}
        scip={m:statistics.median(r['solve_seconds'] for r in values) for m,values in group.items()}
        forced=[r for r in rows if r['instance_id']==item['id'] and r['variant']=='forced_reuse']
        summaries.append({'id':item['id'],'all_optimal_same_objective':equal,'all_proven_infeasible':infeasible,'pipeline_medians':medians,'scip_medians':scip,
            'speedup':medians['original']/medians['accelerated'] if equal else None,
            'accepted_starts':sum(r['warm_start']['accepted'] for r in group['accelerated']),
            'forced_reuse_accepted':sum(r['warm_start']['accepted'] for r in forced),
            'forced_reuse_pipeline_median':statistics.median(r['pipeline_seconds'] for r in forced) if forced else None,
            'statuses':{m:[r['status'] for r in values] for m,values in group.items()}})
    write_json(out/'summary.json',{'cases':summaries,'policy':policy,'immutable_after_tests':True})
    lines=['# 冻结离线优化跨场景评测','','训练：Mesh / DGX1；策略验证：NDv2；拓扑测试：DGX2。另设同族配置变化测试，不能混称为新拓扑类型。',
        '测试阶段不更新参数策略或调度库。所有时间均为本次实测；历史见过这些拓扑构造，不能称为开发过程完全盲测。','',
        '| 新场景 | 原版总秒 | 优化冷启动总秒 | 冻结加速总秒 | 同最优目标 | 热启动接受 |',
        '| --- | ---: | ---: | ---: | --- | ---: |']
    for row in summaries:
        m=row['pipeline_medians'];quality='同最优目标' if row['all_optimal_same_objective'] else '均证明不可行' if row['all_proven_infeasible'] else '需检查'
        lines.append(f"| {row['id']} | {m['original']:.3f} | {m['optimized_cold']:.3f} | {m['accelerated']:.3f} | {quality} | {row['accepted_starts']}/3 |")
    lines += ['',f"SCIP 策略：{policy['selection']}。原模型与候选都使用同一实际 bandwidth/latency 覆盖参数。",
        '跨不兼容拓扑不会强行套用旧调度；精确 formulation 仍复用，SCIP 正常冷启动。所有新解均恢复到新场景原模型校验。',
        '自动热启动仅尝试离线/历史求解较慢的来源，阈值为训练准备时间中位数的 5 倍且不少于 0.25 秒。forced_reuse 对照单独记录，验证兼容性而不强制生产启用。',
        '总时间口径为工作进程内准备、调度库校验、SCIP 和最终验证，不含解释器启动。首次加载包和离线训练成本单独发生。',
        '部署：accelerator/solve.py --input 新场景.json --output 结果.json；可选 --cache 指向包外的生产调度缓存。无需 agent 或 API key。','']
    (out/'report.md').write_text('\n'.join(lines),encoding='utf-8');print(out/'report.md',flush=True)

if __name__=='__main__':main()
