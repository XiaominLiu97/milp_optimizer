"""Train-only Claude Code coordination for fixed MILP trials."""
import ast,re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from .evolution_team import new,restore,CONTRACT
from .evolution_kernel import compile_algorithm
from .storage import read_json,write_json

IDS=('prop','sepa','branch')
PROOF=[
'One-shot AllGather, fixed sparse inventory MILP, binary flows and persistent buffers. Source owns each chunk initially. GPU transmission requires possession at send time. Positive integer travel. Each nonlocal GPU receives that chunk exactly once.',
'Any directed temporal boundary is valid on a pure GPU graph. The host fixes source outside and destination at cutoff D. Every path arriving by D must use an arc from outside to inside. Waiting goes forward in time and cannot enter a prefix set. The host sums ALL crossing flows even if absent from LP support. Algorithm chooses intermediate labels only. Switch graphs skipped for this cut.',
'Every propagation is independently certified on fresh bounds by checking minimum LHS conditional on the opposite bit. Every branch is checked for membership in the non-empty SCIP priority integer LP set. No solver object available.']
def admit(k,src,previous=None):
    if previous and ast.dump(ast.parse(previous))==ast.dump(ast.parse(src)):raise ValueError('Reimplement logic; identical AST')
    f=compile_algorithm('partition' if k=='sepa' else k,src)
    if k=='prop':
        for rows,rhs,want in [([(0,1,1,1),(1,-1,0,1)],0,(1,1)), ([(0,1,1,1),(1,1,0,1)],1,(1,0))]:
            if want not in f(rows,rhs):raise ValueError(f'Expected {want} on {rows} with rhs={rhs}. Test both free values.')
    elif k=='sepa':
        rows=[(0,1,0,1,.4,0,2,4),(1,2,1,2,.4,0,2,4),(1,2,2,3,.4,0,2,4)]
        cuts=f(rows)
        if type(cuts)!=dict or type(cuts.get(1))!=int or cuts[1]<2:
            raise ValueError('Witness repeated sends 1->2 at times 1 and 2 require threshold T_1 >=2 to separate, return dict {1:2} or larger. Use integer times.')
    return src

def generate(t,gen,evidence,parent=None,ids=IDS,validator=admit):
    catalog=read_json(t.run/'team.json')['nodes']
    base=dict(round=gen,math=PROOF,training_feedback=evidence,reward='fixed MILP pipeline time / plugin pipeline time. For incomplete proofs charge twice cutoff plus preparation. Higher is better. No held-out data.')
    def ask(key,ctx,i=0):
        tag=gen+'_'+key+('_retry'+str(i) if i else '')
        path=t.run/'agents'/tag
        if path.exists():
            if (path/'response.json').exists():return read_json(path/'response.json')
            return dict(approve=False,files=[],summary='transient service error')
        with t.lock:t.team['nodes'][tag]=dict(catalog[key],title=gen+' · '+catalog[key]['title'])
        return t.ask(tag,ctx)
    def lead():
        for n in range(3):
            r=ask('lead',base,n)
            if r['approve']:return r['summary']
        raise ValueError('No design brief')
    def specialist(k,brief):
        prior=parent['programs'][k] if parent else None
        ctx=dict(base,brief=brief,contract=CONTRACT)
        if prior:ctx.update(previous=prior,task='Use the measured signals to implement a different algorithm or change the data structure and control flow. No cosmetic or scalar-only edits.')
        ctx['syntax_note']='No ternary conditional expressions, no tuple or list slicing, no .items or .keys. Use simple for/if statements. Keep under 25 lines.'
        if k=='sepa':ctx['test']='On [(0,1,0,1,.4,0,2,4),(1,2,1,2,.4,0,2,4),(1,2,2,3,.4,0,2,4)] the result must include key 1 with integer threshold >=2. Use send time row[2] and arrival row[3].'
        for n in range(8):
            r=ask(k,ctx,n)
            if not r['approve'] or len(r['files'])!=1 or r['files'][0]['path']!='solver.py':continue
            src=r['files'][0]['content']
            try:return validator(k,src,prior)
            except Exception as exc:
                ctx.update(repair=str(exc)[:230],failed=src[:2400])
                if n>1:ctx.pop('failed',None)
        raise ValueError('No admissible '+k)
    with ThreadPoolExecutor(max_workers=4) as pool:
        if not parent:
            head=pool.submit(lead)
            programs=dict(zip(ids,pool.map(lambda k:specialist(k,'Develop independent baseline hypotheses.'),ids)))
            brief=head.result()
        else:
            brief=lead()
            programs=dict(zip(ids,pool.map(lambda k:specialist(k,brief),ids)))
    contract={k:catalog[k]['prompt'] for k in ids}
    for n in range(5):
        ctx=dict(math=PROOF,contract=contract,programs=programs,lead=brief)
        if n>=3:
            ctx.update(contract=dict(prop='rows=(id,a,lb,ub), binary sum(a*x)<=rhs. Return implied (id,bit) pairs.',
                sepa='rows=(u,v,send,arrival,positive LP,source,dest,D). Return integer thresholds. Adapter reconstructs all crossings.',
                branch='rows=(id,u,v,send,delay,cap,load,frac,pseudo,slack), nonempty, return eligible id.'),
                lead='Review correctness only. Return a concise verdict.')
        if 'trigger' in ids:
            ctx['contract']=dict(prop='signed binary row, opposite bit independently checked',sepa='one or up to 3 integer prefix maps, host reconstructs all crossing arcs',branch='return one fractional candidate id, host checks',trigger='single feedback row, integer 0..8 bounds effort or skips callback')
        review=ask('review',ctx,n)
        if review['approve']:break
        if (t.run/'agents'/(gen+'_review'+('_retry'+str(n) if n else ''))/'response.json').exists():
            raise ValueError('Mathematical review declined: '+review['summary'])
    else:raise ValueError('Review unavailable')
    result=dict(programs=programs,feedback=evidence,brief=brief)
    write_json(t.run/(gen+'.json'),result)
    t.state.setdefault('rounds',{})[gen]=result
    t.state.update(status=gen+'_approved')
    t.event('数学审查通过',gen)
    return result

def launch(args):
    if args.parent_trial and not re.fullmatch('[0-9]{8}-[0-9]{6}-[a-f0-9]{6}',args.parent_trial):raise ValueError('Invalid trial ID')
    out=Path(args.output)
    t=restore(out/args.parent_trial) if args.parent_trial else new(Path(args.team),out)
    if (t.run/'audit.json').exists():raise ValueError('Trial already audited')
    t.state.update(status='running')
    if args.parent_trial:t.event('恢复实验','沿用已通过的算法及已完成的配对记录')
    try:
        if not (t.run/'first.json').exists():
            generate(t,'first',dict(previous='Root LP-heavy and tree-heavy workloads. Prior propagation scans were expensive. First-generation branch favored local congestion. Past separator considered only one link. Explore multi-hop cuts.'))
        if args.hard_backend=='full':
            from .hard_study import evolve
            evolve(t,Path(args.hard_pool))
        return t.run
    except BaseException as exc:
        t.state.update(status='failed')
        t.event('暂停',str(exc)[:260])
        raise
