"""Install the new design in the existing loopback Studio without starting a job."""
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.request import Request, urlopen
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from milp_lab.storage import read_json, write_json

base = 'http://127.0.0.1:8765'
with urlopen(base+'/api/state',timeout=5) as response:
    state = json.load(response)
if 'mapping_repair_attempts' not in state.get('config',{}):
    raise RuntimeError('Studio is running an older controller. Finish its jobs and restart Studio before installing this design; CLI run-exact-team.ps1 already uses the new controller.')
backup = ROOT/'.local'/('exact-team-design-backup-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
write_json(backup/'design.json',{key:state.get(key) for key in ('team','config','project')})
active = read_json(ROOT/'teams/exact-active.json')
for path,payload in [('/api/team',{'team':read_json(ROOT/active['team'])}),
                     ('/api/config',{'config':read_json(ROOT/active['live_config'])}),
                     ('/api/project',{'project':active['project']})]:
    request = Request(base+path, data=json.dumps(payload).encode(),
                      headers={'X-Studio-Token':state['token'],'Content-Type':'application/json'},method='POST')
    with urlopen(request,timeout=5) as response:
        json.load(response)
print('Installed six-agent exact team and selected project; previous design backed up; no job started')
