"""Generate a clean-context team for topology-held-out experiments."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.build_exact_team import build
from milp_lab.storage import read_json,write_json
from milp_lab.team import validate_team

def build_team():
    team=build()
    team['name']='TECCL 按拓扑隔离的精确优化团队'
    reference=(ROOT/'docs/topology-agent-methodology.md').read_text(encoding='utf-8')
    for node in team['nodes']:
        node['reference']=reference
        if node['role'] != 'reporter':
            node['prompt']+=' Use training evidence only. Do not request held-out instances or measurements. Preserve correctness throughout the original parameter domain.'
        if node['role'] in ('tuning','heuristic'):
            node['upstream_failure_policy']='champion'
            node['prompt']+=' If upstream_fallback is present, optimize the supplied verified champion independently. Use its source and measurements as the base; explain no-change when no supported improvement exists.'
        if node['role']=='formulation':
            node['prompt']=('Apply only the mathematically verified upper-bound max projection this round. '
                'Replace aux=max(outgoing), b>=aux by one b>=flow per outgoing arc for ordinary nodes '
                'and nonsymmetric copying switches. Keep symmetric equality, no-copy sum branches, '
                'fixed-min and TOTAL_DEMAND unchanged. Prove projection and lifting; b=1,f1=f2=1 '
                'must remain legal. Reconstruct eliminated auxiliaries from actual solved flows and '
                'buffer indices, identifying switch semantics from the complete original topology '
                'constructor. Do not guess node counts or infer switches from solution values. '
                'Use concise source edits and a complete mapping. No historical seed, no held-out '
                'measurements. Code must be valid throughout the declared parameter domain, '
                'not specialized to the supplied training topology. '
                'Read diagnostic.mapping_contract for observed original variable names and distinct index ranges. '
                'Enumerate (s,i,c,k) from actual buffer names; parse flow as (s,i,j,c,k). '
                'Create an auxiliary only when the original node_constraint_helper creates it. '
                'Use the existing describe(params) helper for switch_indices; import describe from model at module scope in mapping.py. '
                'The loader supports sibling imports during module loading. Keep original topology/describe helpers unchanged. '
                'For removed upper-bound max auxiliaries compute max of outgoing flows with zero for absent arcs. '
                'Trace original constructor branches for switch membership. Retain all untouched branch variables. '
                'Before returning, trace each index and comprehension variable through the complete mapping function.')
    return validate_team(team)

def main():
    team=build_team()
    write_json(ROOT/'teams/topology-optimization.json',team)
    for suffix in ('live','config'):
        config=read_json(ROOT/f'teams/exact-optimization.{suffix}.json')
        config['mapping_repair_attempts']=3
        write_json(ROOT/f'teams/topology-optimization.{suffix}.json',config)
    write_json(ROOT/'teams/exact-active.json',dict(project='examples/teccl_topology_split_v1',
        team='teams/topology-optimization.json',live_config='teams/topology-optimization.live.json',
        full_config='teams/topology-optimization.config.json'))
    for node in team['nodes']:
        file=ROOT/'.claude/agents'/f"topology-{node['id']}.md"
        file.parent.mkdir(exist_ok=True)
        file.write_text(f"---\nname: topology-{node['id'].replace('_','-')}\ndescription: {node['label']} with topology-held-out evaluation\ntools: Read\n---\n\nRead docs/topology-agent-methodology.md.\n\n{node['prompt']}\n\nReturn a structured proposal; the controller executes experiments and enforces file boundaries.\n",encoding='utf-8')
    print('Generated clean-context topology team; active launch profile updated')

if __name__=='__main__':main()
