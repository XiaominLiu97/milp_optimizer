"""Resume interrupted held-out evaluation from committed rows. No regeneration or fitting."""
import sys,json,hashlib
from pathlib import Path
from .evolution_study import (restore,read_json,digest,accelerator,SOURCE,SPLITS,
        measure,summarize,passed,acquire_lock,ROOT,write_json,now)
from .evolution_report import finalize
def resume(run):
    t=restore(run)
    f=read_json(run/'freeze.json')
    d=read_json(run/'plan.json')
    if (run/'audit.json').exists() or t.state['freeze']!=f:raise ValueError('Not an interrupted frozen trial')
    for path,key in [(run/'plan.json','plan'),(run/'bundle/manifest.json','manifest'),(SOURCE/'bundle/manifest.json','source')]:
        if digest(path)!=f[key]:raise ValueError('Frozen inputs changed')
    raw=(run/'measurements.jsonl').read_bytes().splitlines(keepends=True)
    rows=list(map(json.loads,raw))
    prefix=[line for line,x in zip(raw,rows) if x['stage'] not in SPLITS]
    if raw[:len(prefix)]!=prefix or hashlib.sha256(b''.join(prefix)).hexdigest()!=f['training']:raise ValueError('Training changed')
    t.resume_rows={(x['stage'],x['instance_id'],x['seed'],x['profile']):x for x in rows}
    if len(t.resume_rows)!=len(rows):raise ValueError('Duplicate row')
    t.state.update(measurements=[{k:v for k,v in x.items() if k not in ('effective_topology','features','warm_start','verification_errors')} for x in rows],status='frozen')
    t.event('恢复冻结测试',str(len(rows))+' 行已保留，只计算缺项')
    prior=accelerator(SOURCE/'bundle')
    prod=accelerator(run/'bundle')
    winner=f['winner']
    for stage in SPLITS:
        if stage in t.state['gates']:continue
        data=measure(t,stage,d[stage],d['test_seeds'],d['limit'],prior,prod,['bare',winner],True)
        q={k:summarize(data,k) for k in ('bare',winner)}
        t.state['results'][stage]=q
        gate=passed(q[winner],d['gate'])
        t.state['gates'][stage]=gate
        if stage=='validation':write_json(run/'validation.json',dict(at=now(),passed=gate))
        t.event(stage,'通过' if gate else '未过稳定性门槛')
    finalize(t)
if __name__=='__main__':
    acquire_lock(ROOT/'runs/joint.lock')
    try:resume(Path(sys.argv[1]))
    finally:(ROOT/'runs/joint.lock').unlink(missing_ok=True)
