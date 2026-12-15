"""Build the distilled, decision-only weak-model team (not free-form discovery)."""
import copy
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from milp_lab.team import default_team, validate_team
from milp_lab.storage import read_json, write_json

ROOT = Path(__file__).resolve().parents[1]
COMMON = '''This workflow uses reviewed exact transformation templates distilled from prior expert work.
Your task is a small decision, not writing an entire implementation. Do not claim you invented the template.
Read only your supplied evidence. Do not infer topology IDs, node counts or held-out performance.
Return a concise structured response. Use summary for the conclusion with concrete source evidence,
assumptions for required mathematical conditions, risks for counterexamples or unsupported branches.
No files except settings.json for the backend experiment role. A decision-only approve=true authorizes
the named template; it is not an empty code proposal. approve=false must identify a concrete unmet condition.
'''

def build():
    templates = {n['role']:n for n in default_team()['nodes']}
    specs = [
        ('diagnostic','diagnostic','源码定位',[], '''Identify the three expensive source constructs from the supplied cards.
Produce a short work order: construct -> relevant domain condition -> exact recipe. Distinguish active
training branches from dormant branches. Do not reject a domain-preserving recipe merely because the
training workload does not exercise it. No implementation or speculative timing claims. files=[].'''),
        ('max_projection','formulation','max 投影',['diagnostic'], '''Audit only max_projection.
Check both directions: existence of continuous auxiliary a=max(binary outgoing) with a<=availability is equivalent
to every outgoing<=availability. GPUs have persistent buffers; copying switches use their existing
latency expression. Keep symmetric-copy and noncopy branches exactly as in the supplied replacement.
The compiler restores eliminated auxiliaries using actual flow names and original topology metadata.
Check no eliminated auxiliary has other objective/constraint uses. Cite the exact retained branch guards.
Read checked_evidence.branch_table FIRST. In the symmetry=true switch branch the max auxiliary and
equality remain in the final else block. Do not confuse it with the preceding elif not symmetry.
For any alleged counterexample, plug its numbers into both original and proposed inequalities.
For example incoming=0, outgoing=1 violates incoming>=outgoing; it is not a feasible projected point.
Return files=[]; approve the supplied rule only if these conditions hold.'''),
        ('fixed_min','formulation','min 固定值消除',['diagnostic'], '''Audit only fixed_min.
For a nonempty collection of binary demand variables, min(d)==1 iff every d==1. Preserve the original
epoch offset, demanded-pair filtering and switch_to_gpu_link_on guard. Auxiliary is restored as min(d).
Check consumers and the supplied replacement, including inactive training branches. files=[].'''),
        ('demand_and','formulation','完成度 AND 重写',['diagnostic'], '''Audit only demand_and.
For N binary demands d, max(sum(d)-N+1,0) equals their Boolean AND. The binary min hull yields the same
integer feasible objective and a tighter relaxation. Preserve objective sense, coefficients and epoch
weights. Other objective branches must be unchanged. Mapping reconstructs old objective auxiliaries,
selector binaries and indicator slacks; do not invent their names. files=[].'''),
        ('scip_parameters','tuning','SCIP 有界实验',['max_projection','fixed_min','demand_and'], '''Choose at most ONE justified SCIP settings experiment from training evidence.
First account for the structural reduction. Default cold-start SCIP is a valid decision if no parameter
change has evidence. No warm start without a verified feasible incumbent; no objective/gap/time/seed
changes, no heuristic replacement, no variable fixing. Return files=[] to retain defaults, or exactly
one settings.json with at most two standard SCIP parameter edits. A separate benchmark accepts or
rejects the experiment; never assume tuning improves performance.'''),
        ('verifier','verifier','组合独立复核',['scip_parameters'], '''Independently audit the selected exact recipes, their compatibility and lifting rules.
Use the before/after methods, unchanged-source binding, mapping source, and original-model training
validation. Do not require dormant branches to appear in training; reason about their supplied source.
Reject an actual counterexample or missing required check, not imagined names inconsistent with source.
Empirical checks are not a formal proof. files=[]; approve only the concrete compiled candidate.'''),
        ('reporter','reporter','冻结结果报告',['verifier'], '''Summarize actual release and measurements only.
Separate template knowledge from model decisions, training/validation/test, solve time/process time,
completed optimum ratios/censored timeouts. No universal speedup or 100x claims. files=[].'''),
    ]
    nodes=[]
    for i,(name,role,label,deps,prompt) in enumerate(specs):
        node=copy.deepcopy(templates[role])
        node.update(id=name,workspace=name,label=label,prompt=COMMON+prompt,skills=[],reference='',
                    depends_on=deps,base_from='champion',tuning_mode='parameters',
                    position={'x':80+i*190,'y':100+(i%3)*180})
        nodes.append(node)
    team=validate_team({'version':1,'name':'TECCL 弱模型精确变换团队','workflow':'exact_recipes_v1','nodes':nodes})
    write_json(ROOT/'teams/exact-recipes.json',team)
    cfg=read_json(ROOT/'teams/topology-optimization.live.json')
    cfg.update(parallel_agents=3,mapping_repair_attempts=0)
    cfg['claude'].update(timeout_seconds=150,max_output_tokens=4096,max_turns=3)
    write_json(ROOT/'teams/exact-recipes.live.json',cfg)
    write_json(ROOT/'teams/exact-recipes.config.json',{**cfg,'seeds':[0,1,2],'time_limit':120})
    # These are the exact prompts also used by the controller's independent CLI calls.
    for node in nodes:
        path=ROOT/'teams/exact-recipes-agents'/f"{node['id']}.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"---\nname: {node['id']}\ndescription: {node['label']}\n---\n\n"+node['prompt']+'\n',encoding='utf-8')

if __name__=='__main__':build()
