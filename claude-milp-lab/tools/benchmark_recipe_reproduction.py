"""Matched cold SCIP benchmark of original, prior expert, and frozen team code.

All variants use the same original outer epoch-search and backend. Only the three
AllGather methods vary. No benchmark feedback is sent to proposal agents.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import textwrap
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from milp_lab.exact_recipes import methods, canonical, catalog
from milp_lab.storage import read_json, write_json, fingerprint
from milp_lab.runner import scrubbed_environment

ROOT=Path(__file__).resolve().parents[1]
UPSTREAM=ROOT.parent/'TE-CCL-main'

def transplant(source,replacements):
    original=methods(source)
    lines=source.splitlines(keepends=True)
    for name,code in sorted(replacements.items(),key=lambda p:original[p[0]].lineno,reverse=True):
        node=original[name]
        lines[node.lineno-1:node.end_lineno]=[textwrap.indent(code,'    ')+'\n']
    value=''.join(lines)
    compile(value,'allgather.py','exec')
    return value

def main():
    p=argparse.ArgumentParser()
    p.add_argument('run',type=Path)
    p.add_argument('--audit-only',action='store_true',help='Rebuild validation/report from saved vectors without rerunning timed solves')
    args=p.parse_args()
    run=args.run.resolve()
    frozen=read_json(run/'frozen_candidate.json')
    if not frozen['exact_training_passed']:raise ValueError('Candidate did not pass exact training and independent review')
    candidate=run/frozen['candidate']
    if fingerprint(candidate)!=frozen['candidate_sha256']:raise ValueError('Frozen candidate changed')
    out=run/'expert-comparison'
    if args.audit_only:
        finish(run,out,read_json(out/'plan.json'),read_json(out/'measurements.json'),candidate)
        return
    out.mkdir(exist_ok=False)
    rules=catalog()['rules']
    baseline=UPSTREAM/'tmp/exact_perf_baseline/teccl'
    base_source=(baseline/'solvers/allgather.py').read_text()
    expert_source=(UPSTREAM/'teccl/solvers/allgather.py').read_text()
    expert_methods=methods(expert_source)
    team_methods=methods((candidate/'model.py').read_text())
    names=[r['method'] for r in rules]
    patches={
        'baseline':{},
        'expert':{name:ast.unparse(expert_methods[name]) for name in names},
        'team':{name:ast.unparse(team_methods[name]) for name in names}}
    plan={'criterion':'Same exact schedules/objectives; median team SCIP time <= 1.25 times expert on iterative NDv2',
        'seeds':[0,1,2],'fixed11_seeds':[0],'settings':'cold; identical frozen backend; no warm starts',
        'transplant':'only three AllGather methods; original iterative outer search retained',
        'recipes':frozen['recipes'],'selected_settings':frozen['selected_settings'],
        'methods_ast_equal':{name:canonical(expert_methods[name])==canonical(team_methods[name]) for name in names},
        'inputs':{},'variants':{}}
    harness=(UPSTREAM/'benchmark_exact.py').read_text()
    harness=harness.replace('rows = []','rows = []\nvectors = []')
    harness=harness.replace('    original(self)', '''    original_variables = self.scip.getVars(transformed=False)
    epoch_count = 1 + max(int(v.name.rsplit('_',1)[1]) for v in original_variables if v.name.startswith('buffer_'))
    early = any(c.name.startswith('early_demand_') or c.name == 'min_total_demand_sat_switch_gpu' for c in self.scip.getConss())
    original(self)''')
    harness=harness.replace('    print(rows[-1], flush=True)', '''    vectors.append(dict(epochs=epoch_count, early=early, epoch_duration=active_formulation.epoch_duration, objective=rows[-1]['objective'],
                        values={v.name:self.scip.getSolVal(sol,v) for v in original_variables} if sol is not None else None))
    print(rows[-1], flush=True)''')
    harness=harness.replace('out.write_text(json.dumps(result, indent=2))',
        "out.with_suffix('.vectors.json').write_text(json.dumps(vectors))\nout.write_text(json.dumps(result, indent=2))")
    # Honor an approved settings experiment, if any, rather than silently dropping it.
    harness=harness.replace('Model.optimize = optimize', '''Model.optimize = optimize
from teccl.solvers.allgather import AllGatherFormulation
original_encode = AllGatherFormulation.encode_problem
active_formulation = None
def audited_encode(self, *args, **kwargs):
    global active_formulation
    active_formulation = self
    return original_encode(self, *args, **kwargs)
AllGatherFormulation.encode_problem = audited_encode''')
    settings=frozen['selected_settings'] or {}
    for variant,changes in patches.items():
        directory=out/variant
        shutil.copytree(baseline,directory/'teccl',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        source=transplant(base_source,changes)
        (directory/'teccl/solvers/allgather.py').write_text(source)
        script=harness
        if variant=='team' and settings:
            script=script.replace('    original(self)','    for key, value in '+repr(settings)+'.items():\n        self.scip.setParam(key, value)\n    original(self)')
        (directory/'benchmark.py').write_text(script)
        plan['variants'][variant]={'allgather_sha256':hashlib.sha256(source.encode()).hexdigest(),
            'backend_sha256':hashlib.sha256((directory/'teccl/scip_backend.py').read_bytes()).hexdigest()}
    workloads={'iterative':UPSTREAM/'scip_inputs/ndv2_upstream_slow.json',
               'fixed11':UPSTREAM/'results/exact_perf/ndv2_exact11.json'}
    for label,path in workloads.items():
        plan['inputs'][label]=read_json(path)
    write_json(out/'plan.json',plan)  # Written before the first timed solve.
    all_rows=[]
    for workload,source in workloads.items():
        for seed in ([0,1,2] if workload=='iterative' else [0]):
            # Alternate expert/team ordering across seeds to reduce systematic drift.
            order=['baseline','expert','team'] if seed%2==0 else ['team','expert','baseline']
            for variant in order:
                directory=out/variant
                dest=out/f'{workload}-{variant}-{seed}.json'
                command=[sys.executable,str(directory/'benchmark.py'),'--input',str(source),
                         '--output',str(dest),'--seed',str(seed)]
                print(f'START {workload} {variant} seed={seed}',flush=True)
                with dest.with_suffix('.log').open('w') as log:
                    subprocess.run(command,cwd=directory,env=scrubbed_environment(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
                row=read_json(dest)
                row.update(workload=workload,variant=variant)
                all_rows.append(row)
                write_json(out/'measurements.json',all_rows)
                print(f"DONE {workload} {variant} seed={seed}: SCIP={row['solve_seconds']:.3f}s wall={row['wall_seconds']:.3f}s",flush=True)
    finish(run,out,plan,all_rows,candidate)


def finish(run,out,plan,all_rows,candidate):
    grouped={v:[r for r in all_rows if r['workload']=='iterative' and r['variant']==v] for v in ('baseline','expert','team')}
    medians={v:statistics.median(r['solve_seconds'] for r in rows) for v,rows in grouped.items()}
    walls={v:statistics.median(r['wall_seconds'] for r in rows) for v,rows in grouped.items()}
    # These original-model audits run AFTER all timed measurements.
    from milp_lab.worker import load_module, verify_solution
    mapper=load_module(candidate/'mapping.py')
    reference_module=load_module(run/'reference/model.py')
    audits=[]
    schedules=[]
    for row in all_rows:
        stem=f"{row['workload']}-{row['variant']}-{row['seed']}"
        schedule=read_json(out/f'{stem}.schedule.json')
        demands=sorted((s,d,c) for s,ds in schedule['6-Demand_Met'].items() for d,cs in ds.items() for c in cs)
        schedules.append({'case':stem,'epochs':schedule['3-Epochs_Required'],
            'finish_time':schedule['4-Collective_Finish_Time'],'demands':demands})
        if row['variant']!='team':continue
        for index,vector in enumerate(read_json(out/f'{stem}.vectors.json')):
            if vector['values'] is None:continue
            raw=plan['inputs'][row['workload']]
            # The standalone original-model adapter excludes CLI output and solver
            # configuration fields; neither belongs to mathematical model input.
            params={section:{k:v for k,v in raw[section].items() if k in allowed}
                    for section,allowed in [('TopologyParams',reference_module._TOPOLOGY_FIELDS),
                                            ('InstanceParams',reference_module._INSTANCE_FIELDS)]}
            params['InstanceParams'].update(num_epochs=vector['epochs'],solution_method=1)
            params['use_one_less_epoch']=vector['early']
            duration_source='original input default'
            if 'epoch_duration' in vector:
                params['InstanceParams']['epoch_duration']=vector['epoch_duration']
                duration_source='captured actual formulation'
            elif row['workload']=='iterative' and index==0:
                # The initial feasible-search mid=estimate/2 and
                # estimate=K*max_chunk_time*C*nodes/2 (frozen scheduler).
                meta=reference_module.describe(params)
                largest=max(1/c+meta['alpha'][i][j] for i,links in enumerate(meta['capacity'])
                            for j,c in enumerate(links) if c>0)
                params['InstanceParams']['epoch_duration']=largest*params['InstanceParams']['num_chunks']*meta['nodes']/4
                duration_source='reconstructed first feasible-search trial from frozen scheduler formula'
            mapped=mapper.map_solution(params,vector['values'])
            feasible,objective,errors=verify_solution(run/'reference',params,mapped,vector['objective'],'minimize')
            audits.append({'case':stem,'subproblem':index,'epochs':vector['epochs'],
                'early':vector['early'],'epoch_duration':params['InstanceParams'].get('epoch_duration'),
                'duration_source':duration_source,'feasible':feasible,'original_objective':objective,'errors':errors})
    schedule_match=all(s['epochs']==10 and abs(s['finish_time']-.05)<1e-9 and
                       len(s['demands'])==210 and s['demands']==schedules[0]['demands'] for s in schedules)
    quality=bool(audits) and all(a['feasible'] and not a['errors'] for a in audits) and schedule_match
    fixed={r['variant']:r for r in all_rows if r['workload']=='fixed11'}
    fixed_equal=all(fixed[v]['rows'][-1]['status']=='optimal' for v in ('expert','team')) and abs(
        fixed['expert']['rows'][-1]['objective']-fixed['team']['rows'][-1]['objective'])<1e-6
    write_json(out/'quality-audit.json',{'original_model_checks':audits,'schedules':schedules,
        'schedule_match':schedule_match,'fixed_optima_equal':fixed_equal,'passed':quality and fixed_equal})
    summary={'plan':plan,'iterative_scip_medians':medians,'iterative_wall_medians':walls,
        'baseline_over_team':medians['baseline']/medians['team'],
        'baseline_over_expert':medians['baseline']/medians['expert'],
        'team_over_expert':medians['team']/medians['expert'],
        'timing_criterion_passed':medians['team']<=1.25*medians['expert'],
        'fixed11':[r for r in all_rows if r['workload']=='fixed11'],
        'quality_audit_passed':quality and fixed_equal,
        'reproduction_passed':quality and fixed_equal and medians['team']<=1.25*medians['expert']}
    write_json(out/'summary.json',summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in ('plan','fixed11')},indent=2),flush=True)

if __name__=='__main__':main()
