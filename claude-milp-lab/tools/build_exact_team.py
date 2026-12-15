"""Generate a reproducible Claude Code team from maintained methodology sources."""
from pathlib import Path
import copy
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from milp_lab.team import default_team, validate_team
from milp_lab.storage import write_json

WORKFLOWS = {
 'diagnostic': ('诊断与实验设计', 'diagnostic', [], 'champion',
  'Read frozen semantics and measured train rows. Separate build, presolve, first incumbent, proof, mapping and wall time. Rank falsifiable hypotheses. Identify applicable max projection and fixed-min rules; protect switch symmetry and copy branches. Return a concrete next experiment with completion criteria, no files. Read prior history before proposing again.'),
 'milp_projection': ('MILP 等价重构', 'formulation', ['diagnostic'], 'champion',
  'Follow the MILP methodology. Implement ONLY the verified projection this round: delete aux=max(outgoing) and b>=aux for normal nodes, and replace them with one b>=flow constraint for EACH outgoing arc. Apply the same per-arc projection ONLY to nonsymmetric copying switches. Preserve the original symmetric equality and no-copy sum branches verbatim. Preserve fixed-min and TOTAL_DEMAND in this experiment. Never aggregate copied outflows: b=1,f1=f2=1 is a legal multicast, so sum(f)<=b is NOT equivalent. A prior live proposal made that error and changed Mesh optimum from -36600 to -30500; it was rejected. Use short exact source edits with supplied SHA256, not a full model replacement. mapping.py must restore removed aux_var_s_i_c_k=max(actual outflows), enumerating indices from existing buffer names and maxima from existing flow names; avoid rebuilding adjacency or guessing node counts. Skip noncopy switch auxiliaries, which did not exist originally. NDv2 chassis=2 has 16 nodes, other counts come from actual buffer keys. Preserve all remaining original variables, including selectors in untouched branches. Explain both projection and lifting and the multicast counterexample. Return code and assumptions, not performance predictions presented as observations.'),
 'scip_parameters': ('SCIP 日志驱动调优', 'tuning', ['milp_projection'], 'milp_projection',
  'Follow the SCIP methodology and the supplied LDST phase. Inspect the inherited formulation measurements; propose a sparse version-valid settings change tied to a specific bottleneck. Test one hypothesis per trial, use measured rejection feedback, and retain default settings when unsupported. Never change budgets, precision, seeds, threads or stop-on-first-solution behavior. Return settings.json only.'),
 'scip_backend': ('SCIP 接口与热启动', 'heuristic', ['milp_projection'], 'milp_projection',
  'This is an exact SCIP backend agent; the internal heuristic role is only the solver.py file permission. Follow the SCIP methodology. Audit configure lifecycle, original-variable access and warm-start provenance. A feasible start is only an incumbent; full SCIP search must continue. Propose solver.py only when this params contract supplies a lawful production source or an algorithm with counted construction cost. Do not invent file access, cache a benchmark answer, call optimize, or fix global variables. If the supplied contract has no usable start and no supported improvement, return approve=true and files=[], describing the missing precondition and next measurable experiment. Avoid generic parameter changes reserved for scip_parameters.'),
 'verifier': ('独立等价性验证', 'verifier', ['milp_projection', 'scip_parameters', 'scip_backend'], 'champion',
  'Independently check every transformed branch, both projection and lifting, original-variable completeness, original objective, parameter domain and exact search. Inspect mapping against absent flow variables and switched/no-copy/symmetric cases. Search for a counterexample. Verify that measured statuses and comparison eligibility match the claim. Reject unsupported claims with actionable proof or mapping obligations; empirical tests alone are not a formal equivalence proof. No files.'),
 'reporter': ('实测与退步报告', 'reporter', ['verifier'], 'champion',
  'Reconcile release, history and measured records. Report live versus demo, selected versus rejected variants, frozen hashes, train/validation/test separation, all regressions and censored timeouts. Separate SCIP seconds, full pipeline seconds and offline LLM cost. Count a speedup only on paired equal-quality completed solves. Clearly state whether the 100x target is attained. No files; report results even when baseline remains selected.'),
}

def build():
    templates = {n['role']: n for n in default_team()['nodes']}
    milp = (ROOT/'docs/exact-milp-methodology.md').read_text(encoding='utf-8')
    scip = (ROOT/'docs/exact-scip-methodology.md').read_text(encoding='utf-8')
    nodes = []
    for index, (name, (label, role, deps, base, workflow)) in enumerate(WORKFLOWS.items()):
        n = copy.deepcopy(templates[role])
        n.update(id=name, label=label, workspace=name, depends_on=deps, base_from=base,
                 skills=[], prompt=workflow, model='', reference=scip if name.startswith('scip_') else milp,
                 position={'x':80+250*index, 'y':180}, tuning_mode='ldst' if role=='tuning' else 'parameters')
        n['ldst'] = {'trials': 2, 'max_edits': 2}
        nodes.append(n)
    return validate_team({'version':1, 'name':'TECCL 精确 MILP + SCIP 优化团队', 'nodes':nodes})

def main():
    team = build()
    write_json(ROOT/'teams/exact-optimization.json', team)
    agents = ROOT/'.claude/agents'
    agents.mkdir(parents=True, exist_ok=True)
    for node in team['nodes']:
        method = 'exact-scip-methodology.md' if node['id'].startswith('scip_') else 'exact-milp-methodology.md'
        text = (f"---\nname: exact-{node['id'].replace('_','-')}\ndescription: {node['label']} for exact TECCL optimization\ntools: Read\n---\n\n"
                f"Read docs/{method} before this task.\n\n{node['prompt']}\n\n"
                'Return a structured proposal for the controller. The controller runs experiments and applies file boundaries; this read-only agent does not run benchmarks or access credentials.\n')
        (agents/f"exact-{node['id']}.md").write_text(text, encoding='utf-8')
    config = {'rounds':2,'parallel_agents':2,'time_limit':30,'gap_limit':0,'seeds':[0,1,2],
              'min_speedup':1.05,'max_slowdown':2,'no_improvement_patience':1,'mapping_repair_attempts':1,
              'claude':{'model':'qwen3.8-flash','timeout_seconds':240,'max_turns':4,'max_budget_usd':2,'max_retries':0,'max_output_tokens':8192}}
    write_json(ROOT/'teams/exact-optimization.config.json', config)
    config.update(rounds=1, seeds=[0])
    write_json(ROOT/'teams/exact-optimization.live.json', config)
    print('Generated six-agent exact team, native definitions, and bounded live/full configurations')

if __name__ == '__main__':
    main()
