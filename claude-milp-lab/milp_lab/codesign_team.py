"""Train-only Claude Code coordination for joint MILP-SCIP trials."""
import ast,re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from .evolution_team import new,restore,CONTRACT
from .evolution_kernel import compile_algorithm
from .storage import read_json,write_json

MILP=('project','form','pack','symmetry','strength')
BACK=('presol','heur','prop','sepa','branch','trigger')
IDS=MILP+BACK
PROOF=[
'One-shot AllGather, exact sparse inventory MILP, binary flows and persistent buffers. Source owns each chunk initially. GPU transmission requires possession at send time. Positive integer travel. Each nonlocal GPU receives that chunk exactly once.',
'Any directed temporal boundary is valid on a pure GPU graph. The host fixes source outside and destination at cutoff D. Every path arriving by D must use an arc from outside to inside. Waiting goes forward in time and cannot enter a prefix set. The host sums ALL crossing flows even if absent from LP support. Algorithm chooses intermediate labels only. Switch graphs skipped for this cut.',
'Every propagation is independently certified on fresh bounds by checking minimum LHS conditional on the opposite bit. Every branch is checked for membership in the non-empty SCIP priority integer LP set. No solver object available.']
PROOF.append('Only pure GPU networks. Interchangeable chunks within source; any assignment can be relabeled into key order. Host verifies projected times, enforces total reception exactly once, validates prefix pack windows, reconstructs eliminated B, checks all heuristic submissions, certifies presolve via exact shortest paths avoiding receiver. Deadline bounds include ALL feasible first hops. No change to objective.')
def admit(k,src,previous=None):
    from .adaptive_team import validate
    if k in ('prop','sepa','branch','trigger'):return validate(k,src,previous)
    if previous and ast.dump(ast.parse(previous))==ast.dump(ast.parse(src)):raise ValueError('Change the algorithm')
    f=compile_algorithm('partition',src)
    rows=[(i,1,2,1,6,3) for i in range(1,6)]
    if k=='form':rows=[(i,2*i,10-2*i,2,6) for i in range(1,6)]
    if k=='pack':rows=[(i,1,1.5,6,1) for i in range(1,6)]
    y=f([r[:5] if k in ('form','pack') else r for r in rows][:1 if k=='heur' else 5])
    if k=='heur':
        if type(y) not in (int,float):raise ValueError('expected scalar')
    elif k in ('symmetry','pack'):
        if not isinstance(y,dict) or not all(type(i)==type(v)==int for i,v in y.items()):raise ValueError('need integer dictionary')
    elif not isinstance(y,list) or not all(type(i)==int for i in y) or (k=='project' and not y):raise ValueError('need list of integer IDs/times; project at least one')
    if k=='form' and (5 not in y or not set(y)<=set(range(1,6))):
        raise ValueError('For (t,2*t,10-2*t,2,6) t=1..5 return a list containing t=5 with all entries 1..5. Return time ids only, prefer suffix when it is shorter.')
    if k=='pack' and not any(1<=v<i<=5 for i,v in y.items()):
        raise ValueError('Must combine at least one pair for (t,1,1.5,6,1), t=1..5. Return {end:start} with some start strictly less than end, both ints in 1..5.')
    return src

def generate(t,gen,evidence,parent=None,ids=IDS,validator=admit):
    catalog=read_json(t.run/'team.json')['nodes']
    base=dict(round=gen,math=PROOF,training_feedback=evidence,reward='Cold paired baseline / variant time including construction and verification. PAR2 on incomplete. Also compare joint against MILP-only and SCIP-only. No held-out data.')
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
            if r['approve']:return r['summary'],(r.get('assumptions') or [''])[0]
        raise ValueError('No design brief')
    def specialist(k,brief):
        prior=parent['programs'][k] if parent else None
        ctx=dict(base,brief=brief,contract=CONTRACT)
        if prior:ctx.update(previous=prior,task='Use the measured signals to implement a different algorithm or change the data structure and control flow. No cosmetic or scalar-only edits.')
        ctx['syntax_note']='No ternary conditional expressions, no tuple or list slicing, no .items or .keys. Use simple for/if statements. Keep under 25 lines.'
        if k=='sepa':ctx['test']='On [(0,1,0,1,.4,0,2,4),(1,2,1,2,.4,0,2,4),(1,2,2,3,.4,0,2,4)] the result must include key 1 with integer threshold >=2. Use send time row[2] and arrival row[3].'
        if k=='form':ctx['test']='Return ONLY a flat list of integer t, no dict, no strings. Prefer suffix when later entries are fewer. Eg [4,5].'
        if k=='project':ctx['test']='On [(1,1,2,1,6,3),(2,1,2,1,6,3),(3,1,2,1,6,3),(4,1,2,1,6,3),(5,1,2,1,6,3)] must return at least one integer t to project. Choose your own selection policy.'
        if k=='pack':ctx['test']='Use for loops exclusively. Return integer times in dict, start <= end, e.g. {2:1,3:1}.'
        if k=='branch':ctx['test']='Return rows[0][0] when there is one candidate. Use exactly for k,u,v,t,delay,cap,load,frac,pseudo,slack in rows: with tuple input, never use r.get or strings, no constants larger than 10000. Initialize best=rows[0][0].'
        if k=='presol':ctx['test']='Compute over numeric tuples exclusively. No type() or isinstance. Return ids from column 0. Work only with the presented tuples.'
        for n in range(14):
            r=ask(k,ctx,n)
            if not r['approve'] or len(r['files'])!=1 or r['files'][0]['path']!='solver.py':continue
            src=r['files'][0]['content']
            try:return validator(k,src,prior)
            except Exception as exc:
                ctx.update(repair=str(exc)[:230],failed=src[:2400],required=catalog[k]['prompt'])
                if n>1:ctx.pop('failed',None)
        raise ValueError('No admissible '+k)
    brief,focus=lead()
    if parent:
        names=re.findall('[a-z]+',focus.lower())
        ids=(next((x for x in names if x in MILP),'project'),next((x for x in names if x in BACK),'trigger'))
    with ThreadPoolExecutor(max_workers=5) as pool:
        programs=dict(parent['programs']) if parent else {}
        programs.update(zip(ids,pool.map(lambda k:specialist(k,brief),ids)))
    for n in range(5):
        ctx=dict(math=PROOF,programs=programs,lead=brief,contract={k:catalog[k]['prompt'][:360] for k in IDS})
        prior_ctx=t.run/'agents'/(gen+'_review'+('_retry'+str(n) if n else ''))/'context.json'
        if prior_ctx.exists() and read_json(prior_ctx)['programs']!=programs:continue
        review=ask('review',ctx,n)
        if review['approve']:break
        if (t.run/'agents'/(gen+'_review'+('_retry'+str(n) if n else ''))/'response.json').exists():
            raise ValueError('Mathematical review declined: '+review['summary'])
    else:raise ValueError('Review unavailable')
    result=dict(rewritten=list(ids),programs=programs,feedback=evidence,brief=brief)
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
        if 'first' in t.state.get('rounds',{}) and not (t.run/'protocol.json').exists():
            try:
                for k,src in t.state['rounds']['first']['programs'].items():admit(k,src)
            except ValueError as exc:
                write_json(t.run/'first-draft.json',t.state['rounds'].pop('first'))
                t.event('结构检查退回',str(exc))
        if 'first' not in t.state.get('rounds',{}):
            generate(t,'first',dict(previous='Prior experiments found callbacks can cost more than saved nodes. Jointly improve model size, bound quality and search on Mesh and DGX1.'))
        if args.codesign=='full':
            from .codesign_study import run as evolve
            evolve(t,Path(args.hard_pool))
        return t.run
    except BaseException as exc:
        t.state.update(status='failed')
        t.event('暂停',str(exc)[:260])
        raise
