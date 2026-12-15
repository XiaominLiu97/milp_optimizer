"""Write inspectable proposal contexts without opening a network connection."""
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from milp_lab.team import preview_node
from milp_lab.storage import read_json, write_json, fingerprint

active = read_json(ROOT/'teams/exact-active.json')
team = read_json(ROOT/active['team'])
config = read_json(ROOT/active['live_config'])
project = ROOT/active['project']
target = ROOT/'runs/exact-team-preview'
for node in team['nodes']:
    write_json(target/f"{node['id']}.json", preview_node(team,node['id'],project,config))
write_json(target/'manifest.json', {'mode':'local_preview_no_api_calls',
    'source_hashes':fingerprint(project),'source_files':sorted(fingerprint(project)),
    'train_ids':[r['id'] for r in read_json(project/'instances.json')['train']],
    'dynamic_fields':['training measurements and SCIP logs','upstream proposals','candidate code','review and release summaries'],
    'excluded':['gateway credentials','memory database','validation/test inputs in proposal contexts'],
    'note':'Preview placeholder metrics are not experimental results; live contexts are frozen per invocation.'})
print(target)
