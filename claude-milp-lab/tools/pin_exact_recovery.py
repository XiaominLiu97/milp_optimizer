"""Continue from a previous real agent proposal, preserving its known failed mapping."""
import argparse
from pathlib import Path
import shutil
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from milp_lab.storage import fingerprint,read_json,write_json

p = argparse.ArgumentParser()
p.add_argument('run',type=Path)
a = p.parse_args()
run = a.run.resolve()
project = ROOT/'examples/teccl_exact_team_v3'
candidate = run/'candidates/r1-milp_projection'
assert read_json(run/'release.json')['backend'] == 'claude_code'
assert fingerprint(project) == fingerprint(run/'reference')
target = project/'seed_candidate'
target.mkdir(exist_ok=False)
for name in ('model.py','mapping.py'):
    shutil.copyfile(candidate/name,target/name)
hashes = fingerprint(candidate)
write_json(target/'manifest.json',{'version':1,'reference_sha256':fingerprint(project),
           'candidate_sha256':{k:hashes[k] for k in ('model.py','mapping.py')}})
write_json(project/'RECOVERY_PROVENANCE.json',{'source_run':str(run),
    'source':'real Claude Code formulation proposal, not manually patched',
    'known_defect':'original-model verification rejects switch auxiliary mapping',
    'action':'one mapping-only live agent repair, then full train/validation/new test gates',
    'test_inputs':'Mesh h10 / NDv2 h14; input-disjoint from previous live test runs'})
provenance = read_json(project/'EXPERIMENT_PROVENANCE.json')
provenance['purpose'] = 'Recovery from a pinned real agent proposal; see RECOVERY_PROVENANCE.json'
write_json(project/'EXPERIMENT_PROVENANCE.json',provenance)
print('Pinned previous live proposal unchanged; its mapping must pass the new repair and all normal gates')
