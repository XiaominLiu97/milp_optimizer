"""Representative topology benchmark. Run under WSL from the repository root."""
import os,sys,json,time,resource,subprocess,re
from pathlib import Path
from math import isclose
root=Path(__file__).resolve().parent
folder=root/'results/topology_bench'
folder.mkdir(exist_ok=True)
cases=[('dgx1_ag','DGX1',1,1,2),('dgx1_a2a','DGX1',1,2,3),('dgx2_h5','DGX2',2,1,5),('ndv2_4','NDv2',4,1,-1),('dgx2_original','DGX2',2,1,400),('ndv2_2_a2a','NDv2',2,2,-1)]
def worker(name,top,ch,col,h):
 import resource
 resource.setrlimit(resource.RLIMIT_AS,(7*1024**3,7*1024**3))
 from teccl.scip_backend import Model
 from teccl.__main__ import main
 config=json.loads((root/'teccl/examples/sample_inputs'/('dgx2_sample.json' if top=='DGX2' else 'ndv2_sample.json')).read_text())
 config['TopologyParams'].update(name=top,chassis=ch,chunk_size=0.000025 if top=='DGX1' else 1/(ch*(8 if top=='NDv2' else 16)))
 config['GurobiParams']['time_limit']=120/3600
 i=config['InstanceParams']; i.update(num_epochs=h,collective=col,epoch_type=2,schedule_output_file=str(folder/(name+'.schedule.json')))
 if top=='DGX1' or col==2:i['solution_method']=1
 config['InstanceParams']['epoch_multiplier']=1
 ref=root/f'teccl/examples/experiments/output_provided/{top}_output/{ch}_chassis/{"AllGather" if col==1 else "AlltoAll"}/Slow/1GB.json'
 result={'case':name,'input':config,'subproblems':[]}
 if ref.exists():
  b=json.loads(ref.read_text()); result.update(reference=str(ref.relative_to(root)),github_seconds=b['Solver_Time'],github_epochs=b['3-Epochs_Required'],github_ms=1000*b['4-Collective_Finish_Time'])
 path=folder/(name+'.json')
 def flush():path.write_text(json.dumps(result,indent=2))
 flush()
 original=Model.optimize
 def optimize(self):
  original(self); sol=self.scip.getBestSol(); result['subproblems'].append(dict(status=str(self.scip.getStatus()),seconds=self.scip.getSolvingTime(),valid=self.scip.checkSol(sol,original=True,completely=True) if sol is not None else None));flush()
 Model.optimize=optimize
 inp=folder/(name+'.input.json');inp.write_text(json.dumps(config))
 sys.argv=['teccl','solve','-i',str(inp)]
 start=time.monotonic()
 try:
  main()
  s=json.loads(Path(i['schedule_output_file']).read_text())
  result.update(scip_seconds=s['Solver_Time'],scip_epochs=s['3-Epochs_Required'],scip_ms=1000*s['4-Collective_Finish_Time'])
  if ref.exists():
   def pairs(d):return sorted(re.sub(r' met by epoch .*','',k) for k in d.get('8-Chunk paths',d.get('7-chunk paths',{})))
   result.update(same_demands=pairs(s)==pairs(b),demand_count=len(pairs(s)),same_ms=isclose(result['scip_ms'],result['github_ms'],rel_tol=1e-7))
 except Exception as e:result['error']=repr(e)
 result['elapsed_s']=time.monotonic()-start;flush()
if __name__=='__main__':
 if len(sys.argv)>1:worker(*next(c for c in cases if c[0]==sys.argv[1]))
 else:
  for c in cases:
   with (folder/(c[0]+'.log')).open('w') as log:
    try:subprocess.run([sys.executable,__file__,c[0]],cwd=root,stdout=log,stderr=log,timeout=180)
    except subprocess.TimeoutExpired:
     p=folder/(c[0]+'.json'); d=json.loads(p.read_text());d.update(error='wall time limit 180 s',elapsed_s=180);p.write_text(json.dumps(d,indent=2))
   print('Completed',c[0],flush=True)

