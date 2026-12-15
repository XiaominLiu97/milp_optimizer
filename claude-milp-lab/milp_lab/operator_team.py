"""Claude Code design stage. Only abstract public math and the DSL are sent."""
from concurrent.futures import ThreadPoolExecutor
from .joint_pipeline import Trial
from .storage import read_json,write_json
from .operator_dsl import parse_program

IDS=('presol','prop','sepa','heur','branch')
MATH=[
 'Binary AllGather, one-shot. A GPU buffer starts with its source chunk only. Each next buffer is previous plus nonnegative arrivals, and the sum including last arrivals is at most one for a nonlocal GPU destination.',
 'Every GPU transmission requires sender buffer=1. A switch transmission requires at least one incoming message, even with copying. Earliest possible arrivals use shortest paths ignoring capacity, nonnegative integer lags, including zero-lag switch outputs where appropriate. Sources that are switches are excluded.',
 'Presolve can only fix values forced zero by a strict earliest-time bound. Demand at t before last equals buffer at t+1. Propagation only tightens proven local bounds on active transformed variables.',
 'Separate only same-commodity GPU-to-GPU prefixes counted as arrivals within horizon. Heuristic proposals undergo full SCIP feasibility checking. Branch only within eligible LP candidates. No limits, fixing guesses, relaxation or solver parameters.'
]
CONTRACT='Return files=[], approve=true if you support testing. assumptions[0] is ONLY comma-separated action IDs with no spaces, assumptions[1] is ONLY the numeric expression, no assignment, no markdown. Larger scores first. Allowed: literal feature names, decimal constants magnitude <=1000, + - * / ( ) and min(a,b) max(a,b) abs(a). No other syntax. Division by near zero returns zero. Max 360 characters, at least 2 different features. Explain in summary and later assumptions.'


def design(path,output):
    team=read_json(path)
    t=Trial(output,team,{'phase':'design'})
    try:
        lead=t.ask('lead',{'math':MATH,'ids':IDS})
        if not lead['approve']:raise ValueError('No lead design')
        def propose(key):
            node=team['nodes'][key]
            context=dict(math=MATH,lead=lead['summary'],actions=node['choices'],features=node['features'],contract=CONTRACT)
            for attempt in range(2):
                label=key
                if attempt:
                    label=key+'_repair'
                    team['nodes'][label]=dict(node,title=node['title']+' · 修复')
                response=t.ask(label,context)
                try:
                    proposal=parse_program(node,response)
                    with t.lock:
                        t.state.setdefault('programs',{})[key]=proposal
                        t.event('算子编译通过',key)
                    return proposal
                except (SyntaxError,ValueError,TypeError) as exc:
                    context['repair']='Prior attempt invalid: '+str(exc)[:120]+'. Follow exact format.'
            raise ValueError('No valid program for '+key)
        with ThreadPoolExecutor(max_workers=3) as pool:
            programs=dict(zip(IDS,pool.map(propose,IDS)))
        pair=lead['assumptions'][0].split('+') if lead['assumptions'] else []
        if len(pair)!=2 or len(set(pair))!=2 or not set(pair)<=set(IDS):pair=['presol','heur']
        decision=t.ask('review',dict(math=MATH,programs=programs,pair=pair))
        if not decision['approve']:raise ValueError('Review did not admit design')
        write_json(t.run/'programs.json',dict(programs=programs,pair=pair))
        t.state.update(status='designed',pair=pair)
        t.event('算子设计完成','+'.join(pair))
    except BaseException as exc:
        t.state.update(status='failed')
        t.event('设计失败',str(exc)[:200])
        raise
    return t.run
