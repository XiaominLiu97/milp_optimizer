"""Adaptive search design via the local Claude Code gateway."""
from pathlib import Path
import ast,re
from .backend_team import new,restore,generate,admit,compile_algorithm,read_json
from .full_pipeline import ROOT

IDS=('prop','sepa','branch','trigger')

def validate(k,src,previous=None):
    if k not in ('trigger','sepa'):return admit(k,src,previous)
    if previous and ast.dump(ast.parse(previous))==ast.dump(ast.parse(src)):raise ValueError('Implement new control flow')
    f=compile_algorithm('partition',src)
    if k=='sepa':
        cuts=f([(0,1,0,1,.4,0,2,4),(1,2,1,2,.4,0,2,4),(1,2,2,3,.4,0,2,4)])
        if type(cuts)==dict:cuts=[cuts]
        if type(cuts)!=list or not 1<=len(cuts)<=3 or not all(type(c)==dict and all(type(i)==type(t)==int for i,t in c.items()) for c in cuts) or not any(c.get(1,-1)>=2 for c in cuts):
            raise ValueError('Need at least one integer threshold map with T[1]>=2 for repeated sends')
        if previous:
            for s,u,d in ((7,4,0),(1,6,3),(5,0,7)):
                alt=f([(s,u,0,1,.3,s,d,5),(u,d,1,2,.3,s,d,5),(u,d,3,4,.3,s,d,5)])
                if isinstance(alt,dict):alt=[alt]
                if not any(type(c.get(u))==int and c[u]>=3 for c in alt):
                    raise ValueError('Also separate relabeled repeated sends at 1 and 3. Destructure for u,v,send,arrival,x,src,dest,D in rows. Threshold on sender must cover latest repetition.')
    else:
        for kind in (1,2,3):
            active=set()
            for depth in ([1,2,4,9] if kind==3 else [0,1,2,6]):
                for i in (1,2,6,18,60):
                    for hit in (0,1):
                        for lp,n in [(120,7),(900,34),(3600,132),(9000,210)]:
                            x=f([(kind,depth,depth+1,lp,n,hit,.02 if hit else 1.,i,i-1,(i-1)*hit,6,12,.7,3,lp//i,0 if hit else i-1)])
                            if type(x)!=int or not 0<=x<=8:raise ValueError('return integer 0..8 only')
                            active.add(x>0)
            if len(active)!=2:raise ValueError(f'Kind {kind} needs both skip and enable on realistic search states. Vary with depth, LP count, prior results or available work.')
        if previous:
            # A successful branch always counts as an action. Stale-only branching
            # gates can pass random states while never falling back in a real tree.
            decisions=set()
            for inc in (0,1):
                for work in (2,24,181):
                    enabled=0
                    for d in range(11):
                        budget=f([(3,d,d+1,2800+130*d,work,inc,.008 if inc else 1.,d+1,enabled,enabled,6,12,.65,3,130,0)])
                        decisions.add(budget>0)
                        enabled+=int(budget>0)
            if decisions!={True,False}:raise ValueError('Branch must enable AND skip in depth 0..10 with successful actions equal to enabled calls, stale 0. Use depth and evidence to leave some nodes to SCIP.')
    return src

def design(t,gen,feedback,parent=None):
    return generate(t,gen,feedback,parent,IDS,validate)

def launch(args):
    if args.parent_trial and not re.fullmatch('[0-9]{8}-[0-9]{6}-[a-f0-9]{6}',args.parent_trial):raise ValueError('Invalid ID')
    out=Path(args.output)
    if args.adaptive_backend=='repair':
        from .adaptive_repair import learn
        if not args.parent_trial:raise ValueError('Provide primary trial ID')
        return learn(out/args.parent_trial,Path(args.team))
    t=restore(out/args.parent_trial) if args.parent_trial else new(Path(args.team),out)
    if (t.run/'audit.json').exists():raise ValueError('Already complete')
    t.state['status']='running'
    try:
        if 'first' not in t.state.get('rounds',{}):
            prior=read_json(ROOT/'runs/hard-backend/20261214-115418-8ed14c/state.json')['results']['second']
            evidence={k:dict(reward=round(s['reward'],4),nodes=s['nodes'],lp=s['lp'],
                actions={o:v['actions'] for o,v in s['operators'].items()}) for k,s in prior.items()}
            design(t,'first',dict(previous_training_screen=evidence,goal='New natural branch-heavy workloads. Runtime activation must exploit LP progress and avoid redundant callbacks. Never change original problem or SCIP settings.'))
        if args.adaptive_backend=='full':
            from .adaptive_study import run
            run(t,Path(args.hard_pool))
        return t.run
    except BaseException as ex:
        t.state.update(status='failed')
        t.event('暂停',str(ex)[:230])
        raise
