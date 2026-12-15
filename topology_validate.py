"""At the Slow 1GB epoch, test feasibility of the published AllGather routes."""
from pathlib import Path
import re,json,sys,time
from teccl.scip_backend import Model
from teccl.__main__ import main
root=Path(__file__).resolve().parent
out=root/'results/topology_bench'
for top,ch in [('NDv2',4),('DGX2',2),('NDv2',2)]:
 name=f'verify_{top}_{ch}'
 p=root/f'teccl/examples/experiments/output_provided/{top}_output/{ch}_chassis/AllGather/Slow/1GB.json'
 base=json.loads(p.read_text())
 config=json.loads((root/f'teccl/examples/sample_inputs/{top.lower()}_sample.json').read_text())
 config['TopologyParams'].update(chassis=ch,chunk_size=1/(ch*(8 if top=='NDv2' else 16)))
 i=config['InstanceParams'];i.update(num_epochs=base['3-Epochs_Required']+1,solution_method=1,schedule_output_file=str(out/(name+'.schedule.json')))
 wanted=set()
 for line in base['7-Flows']:
  m=re.fullmatch(r'Chunk (\d+) from (\d+) traveled over (\d+)->(\d+) in epoch (\d+)(?: via switches (\d+))?',line)
  assert m,line
  c,s,a,b,k=map(int,m.groups()[:5]);w=m.group(6)
  if w:
   wanted.add((s,a,int(w),c,k));wanted.add((s,int(w),b,c,k+1))
  else:wanted.add((s,a,b,c,k))
 def verify(self):
  remaining=set(wanted)
  for var in self.scip.getVars():
   if var.name.startswith('flow_'):
    key=tuple(map(int,var.name.split('_')[1:])); val=int(key in wanted);remaining.discard(key)
    self.scip.chgVarLb(var,val);self.scip.chgVarUb(var,val)
  assert not remaining,remaining
  self.scip.optimize()
  outcome.update(status=str(self.scip.getStatus()),valid=self.SolCount>0 and self.scip.checkSol(self.scip.getBestSol(),original=True,completely=True))
 temp=out/(name+'.input.json');temp.write_text(json.dumps(config))
 Model.optimize=verify
 outcome=dict(reference=str(p.relative_to(root)),route_hops=len(wanted),note='All archived sends fixed; feasibility validation, not independent synthesis.')
 sys.argv=['teccl','solve','-i',str(temp)]
 main()
 if outcome['valid']:
  fresh=json.loads(Path(i['schedule_output_file']).read_text());outcome.update(epochs=fresh['3-Epochs_Required'],matches=base['3-Epochs_Required']==fresh['3-Epochs_Required'] and set(base['8-Chunk paths'])==set(fresh['8-Chunk paths']),demands=len(fresh['8-Chunk paths']))
 (out/(name+'.json')).write_text(json.dumps(outcome,indent=2));print(name,outcome,flush=True)
