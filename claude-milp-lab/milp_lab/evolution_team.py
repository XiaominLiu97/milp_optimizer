"""Claude Code invents executable pure operator algorithms on training feedback."""
from concurrent.futures import ThreadPoolExecutor
import ast, threading
from .joint_pipeline import Trial,read_json,write_json
from .operator_team import MATH

IDS=('prop','sepa','branch')
CONTRACT="""Return approve true and exactly one files item path solver.py content UTF-8 pure Python source, just one function propose with the specified arguments. This function is called by a trusted SCIP adapter. No other functions, imports, decorators, annotations, docstrings, file access or SCIP calls. Up to 42 short lines. Only numeric literals, local variables, tuples/lists/dicts, indexing, assignments, if/else, return, for loops over rows, lists or range(len(rows)), break/continue, arithmetic (+ - * / // %), comparisons, boolean operators. No comprehensions, generators, lambda, while, slicing, recursion, bit ops, exponentiation, globals or strings. Allowed functions abs,min,max,len,int,float,round,range; only methods list.append and dict.get. Build data structures and control flow yourself. Do not emit Markdown. Main goal is fast, inventive code; prevent zero division."""
def new(path,out):
    return Trial(out,read_json(path),dict(phase='evolution'))

def restore(run):
    t=Trial.__new__(Trial)
    t.lock=threading.RLock()
    t.run=run
    t.rows=[]
    t.state=read_json(run/'state.json')
    t.team=read_json(run/'team.json')
    t.team['nodes']=t.state['team']
    return t

def generate(t,phase,evidence,previous=None):
    catalog=read_json(t.run/'team.json')['nodes']
    def query(k,ctx,attempt=0):
        label=phase+'_'+k+('_repair'+str(attempt) if attempt else '')
        archive=t.run/'agents'/label
        if archive.exists():
            if (archive/'response.json').exists():return read_json(archive/'response.json')
            return dict(approve=False,files=[],summary='API failure')
        with t.lock:
            t.team['nodes'][label]=dict(catalog[k],title=phase+' · '+catalog[k]['title'])
        return t.ask(label,ctx)
    context=dict(math=MATH,train=evidence,phase=phase)
    lead=query('lead',context)
    if not lead['approve']:lead=query('lead',context,1)
    if not lead['approve']:raise ValueError('Lead unavailable')
    combo=lead['assumptions'][0].replace(' ','').split(',')
    if len(set(combo))<2 or not set(combo)<=set(IDS):raise ValueError('Invalid team combination')
    def expert(k):
        ctx=dict(context,lead=lead['summary'],contract=CONTRACT)
        if previous:
            ctx.update(parent=previous['programs'][k],task='Mutate the algorithm based on measured training evidence. Change logic or data structure. Parameter-only or cosmetic changes are not sufficient.')
        if k=='sepa':
            ctx['checks']='Use actual times rows[j][0] never loop index j. Produce a violation on [(2,.4,.4),(3,.4,.5)] with prefix .8 > .5. Propagate mathematical signs correctly.'
        if k=='prop':
            ctx['checks']='Counterexample x-y<=0 with x fixed at 1 implies y=1. Negative coefficients require upper endpoints for minimum activity. Skip fixed variables. Return binary integers.'
        if k=='branch':
            ctx['checks']='Aggregate across different links e.g. node pressure or different time slots. All denominators guarded even for negative slack.'
        for attempt in range(8):
            if attempt>=3:
                ctx.pop('invalid_proposal',None)
                ctx.pop('parent',None)
                ctx['task']='Rebuild algorithm from first principles. '+ctx['checks']+' Follow the exact counterexample diagnostics. Keep it concise and linear time.'
                if k=='sepa':
                    ctx['proof']='Every prefix sum of F is bounded by B at the last included time. Search prefixes algorithmically for violated subsets. Use unit coefficients, never scale by LP values. For [(7,.4,.4),(10,.4,.5)] example valid cut ([(7,1,0),(10,1,-1)],0). Each returned tuple first field MUST be the time from the input. Empty cut ok only if no violation.'
                if k=='prop':
                    ctx['proof']='Skip all already fixed variables. On each free variable try forcing opposite values; when minimum achievable LHS with that value exceeds rhs, emit the other value. Check [(0,1,1,1),(1,-1,0,1)] rhs 0 yields exactly [(1,1)].'
            r=query(k,ctx,attempt)
            try:
                if not r['approve'] or len(r['files'])!=1 or r['files'][0]['path']!='solver.py':raise ValueError('Expected solver.py')
                code=r['files'][0]['content']
                tree=ast.parse(code)
                if previous and ast.dump(tree)==ast.dump(ast.parse(previous['programs'][k])):raise ValueError('Repeated algorithm')
                from .evolution_kernel import compile_algorithm
                proposal=compile_algorithm(k,code)
                if k=='prop':
                    for a,b,rhs,expected in [(1,-1,0,1),(1,1,1,0)]:
                        probe=[(0,a,1,1),(1,b,0,1)]
                        if (1,expected) not in proposal(probe,rhs):
                            raise ValueError('No real inference. Expected variable 1 assigned '+str(expected)+' on '+str(probe)+' rhs='+str(rhs)+'. Test lb!=ub before propagating.')
                if previous and k=='sepa':
                    from .evolution_kernel import valid_cut
                    rows=[(2,.4,.4),(3,.4,.5)]
                    terms,rhs=proposal(rows)
                    if not valid_cut(rows,(terms,rhs)) or sum(a*.4+b*(.4 if j==2 else .5) for j,a,b in terms)<=rhs:
                        raise ValueError('Missed violation. Return [(2,1,0),(3,1,-1)],0 or another valid separating inequality on this counterexample.')
                return code
            except (SyntaxError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
                msg=str(exc)
                if k=='prop' and msg.startswith('Unsound bound'):
                    msg='Skip every already fixed variable first (if lb==ub: continue). Force the minimum activity endpoint only if alternative infeasible. x-y<=0 at x=1 forces y=1.'
                if k=='sepa' and msg.startswith('Invalid cut'):
                    msg='Do not quantize LP values. For a flow prefix ending at j, sum of unit F coefficients minus buffer B at j <=0. Output actual times e.g. (rows[i][0],1,0).'
                if r['files'] or 'repair' not in ctx:ctx['repair']=msg[:170]
                if r['files']:ctx['invalid_proposal']=r['files'][0].get('content','')[:3000]
        raise ValueError('No admitted algorithm for '+k)
    with ThreadPoolExecutor(max_workers=3) as pool:
        programs=dict(zip(IDS,pool.map(expert,IDS)))
    guard='Only actions independently certified by inequality bound arithmetic, complete cut truth table or membership in the LP priority set can reach SCIP. Others are rejected.'
    review_ctx=dict(programs=programs,guards=guard,math=MATH,
        interfaces={k:catalog[k]['prompt'] for k in IDS},
        adapter=[
          'Guarded call contract implemented by trusted adapter, separate from pure functions. Branch is NEVER called with empty input. Only SCIP priority fractional integer flow candidates, positive capacity. Return must be integer member of supplied candidate IDs or rejected. No continuous or fixed variables.',
          'Sepa rows are same GPU link/source/chunk and arrive in horizon. Each returned (t,a,b) is a*F[t]+b*B[t] with t the time, third field b is the sender buffer coefficient, never a constant. Sum terms <= integer rhs. All F and B binary. Sum F<=1. B nondecreasing. F[t]<=B[t]. Times increasing may have gaps. Prefix sum F through t <= B[t] follows immediately. Unit coefficients and rhs=0 are allowed.',
          'Independent separation validator rejects negative rhs. For EVERY possible binary buffer step including never available, checks sum of b in suffix plus max(0, largest a in suffix) <= rhs, equivalent to enumerating no send or each unique send. No action reaches SCIP unless passed and violated.',
          'Propagation receives binary variables with fresh local bounds. Adapter independently checks minimum LHS after forcing the opposite value exceeds rhs.'])
    for n in range(6):
        key=phase+'_review'+('_repair'+str(n) if n else '')
        old=t.run/'agents'/key/'context.json'
        if old.exists() and read_json(old).get('programs')!=programs:continue
        review=query('review',review_ctx,n)
        if review['approve']:break
        review_ctx['prior_review']=review['summary']
    else:raise ValueError('Review declined')
    if not review['approve']:raise ValueError('Review declined')
    result=dict(programs=programs,combo=list(dict.fromkeys(combo)),train=evidence)
    write_json(t.run/(phase+'.json'),result)
    t.state.setdefault('rounds',{})[phase]=result
    t.state['status']=phase+'_designed'
    t.event('算法生成与审查完成',phase)
    return result

def launch(path,out,mode,parent,generations=2):
    t=restore(out/parent) if parent else new(path,out)
    if parent and (t.run/'freeze.json').exists():raise ValueError('Already frozen')
    if parent and t.state['status']=='failed':
        t.state['status']='running'
        t.event('从检查点恢复','复用已验证的提案与训练反馈')
    try:
        if not parent or not (t.run/'seed.json').exists():
            generate(t,'seed',dict(history='Earlier training: repeated full scans expensive, rare branching, dense cumulative projection costly. Keep sparse inventories. No test labels available.'))
            if mode=='seed':return t.run
        from .evolution_study import evolve
        evolve(t,mode,generations)
    except BaseException as exc:
        t.state['status']='failed'
        t.event('中断',str(exc)[:200])
        raise
    return t.run
