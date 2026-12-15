"""Training-only gate repair. Never modifies or reselects the frozen candidate."""
from pathlib import Path
import json,shutil,sys
from .adaptive_team import new,restore,validate,compile_algorithm,read_json,ROOT
from .backend_team import CONTRACT,PROOF
from .adaptive_study import (feedback,records,ADAPTER,digest,write_json,measure,prepare,acquire_lock,stats)

def cold_check(src,prior):
    validate('trigger',src,prior)
    f=compile_algorithm('decision',src)
    for kind in (1,2,3):
        outcomes=set()
        for inc in (0,1):
            enabled=stale=actions=0
            for j in range(1,21):
                depth=min(10,(j-1)//2)
                row=(kind,depth,j,2200+125*j,40,inc,.006 if inc else 1.,j,enabled,actions,6,12,.74,3,2200 if j==1 else 125,stale)
                budget=f([row])
                if type(budget)!=int or not 0<=budget<=8:raise ValueError('Budget error')
                outcomes.add(budget>0)
                if budget:
                    enabled+=1
                    productive=kind==3 or enabled%3==0
                    actions+=int(productive)
                    stale=0 if productive else stale+1
            if enabled<1:raise ValueError(f'Kind {kind} never starts with inc={inc}. Need a first call irrespective of zero productivity.')
        if outcomes!={False,True}:raise ValueError(f'Kind {kind} must sometimes skip when the first two actions fail. Branch may alternate by depth even with positive history.')
    return src

def learn(primary,team):
    out=primary.parent.parent/'adaptive-coldstart'
    t=new(team,out)
    prior=read_json(primary/'second.json')['programs']
    cohort=[r for r in records(primary/'measurements.jsonl') if r['stage']=='second']
    if len(cohort)!=18:raise ValueError('Missing training block')
    signals=feedback(cohort)
    ctx=dict(contract=CONTRACT,training=signals,previous=prior['trigger'],
        repair='Correct cold start with zero productivity. The previous gate stops separator forever. Always permit a first exploratory call in all three families regardless of incumbent, skip some later opportunities in each family, allow reactivation. Branch successful history enabled=actions, stale=0, skip some odd depth nodes even then. Separator and prop must sometimes skip after unproductive calls. No ternary expressions, no strings or comprehensions. Short direct code. Use only training evidence. Do not use scenario IDs.')
    def ask(key,i,context):
        tag='repair_'+key+str(i)
        t.team['nodes'][tag]=dict(t.team['nodes'][key],title='冷启动修复 · '+t.team['nodes'][key]['title'])
        return t.ask(tag,context)
    for i in range(6):
        r=ask('trigger',i,ctx)
        if not r['approve'] or len(r['files'])!=1 or r['files'][0]['path']!='solver.py':continue
        try:src=cold_check(r['files'][0]['content'],prior['trigger'])
        except Exception as ex:
            ctx.update(failed=r['files'][0]['content'],counterexample=str(ex))
            continue
        break
    else:raise ValueError('Cold-start repair failed')
    for i in range(4):
        review=ask('review',i,dict(math=PROOF,program=src,task='Only gate changed. Does it safely choose 0..8 work, allow cold starts at zero enable count and sometimes skip? Host independently validates. No solver access.'))
        if review['approve']:break
        if (t.run/'agents'/('repair_review'+str(i))/'response.json').exists():raise ValueError('Review rejected')
    else:raise ValueError('Review unavailable')
    t.state.update(status='approved',primary=primary.name,design=dict(adapter=digest(ADAPTER)),rounds={
       'previous':dict(programs=prior),'repaired':dict(programs=dict(prior,trigger=src),feedback=signals)})
    t.event('冷启动策略','通过独立复核，仅在筛选训练样本上复测')
    write_json(out/(primary.name+'.json'),dict(trial=t.run.name))
    return t.run

def evaluate(primary):
    out=primary.parent.parent/'adaptive-coldstart'
    t=restore(out/read_json(out/(primary.name+'.json'))['trial'])
    if t.state.get('primary')!=primary.name or t.state.get('status') not in ('approved','running'):raise ValueError('No pending repair')
    lock=ROOT/'runs/joint.lock'
    acquire_lock(lock)
    try:
        d=read_json(primary/'protocol.json')
        t.state['design']['seeds']={'repair':[997]}
        items=[x for x in d['splits']['train'] if x['id'] in d['screen']]
        t.cache={(r['stage'],r['instance_id'],r['seed'],r['profile']):r for r in records(t.run/'measurements.jsonl')}
        engine=prepare(t)
        variants=dict(fixed=['previous','fixed'],previous=['previous','joint'],repaired=['repaired','joint'])
        res=measure(t,engine,'repair',items,variants)
        if res['repaired']['errors'] or not res['repaired']['operators']['sepa']['enabled']:raise ValueError('Failed repair')
        t.state.update(status='complete')
        t.event('训练复测','完成，不参与验证、测试或发布')
        print(json.dumps({k:[r['reward'],r['proofs'],r['operators'].get('sepa',{}).get('enabled')] for k,r in res.items()}))
        from .adaptive_report import attach_repair
        attach_repair(primary,t)
    finally:lock.unlink(missing_ok=True)

if __name__=='__main__':evaluate(Path(sys.argv[1]))
