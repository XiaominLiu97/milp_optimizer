"""Bounded arithmetic with no code execution, IO, attributes or arbitrary names."""
import ast
import math
import operator

OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,
     ast.Div:lambda a,b:a/b if abs(b)>1e-9 else 0.0}
CALL={'min':min,'max':max,'abs':abs}


def score_function(expr,features):
    if not isinstance(expr,str) or len(expr)>360:raise ValueError('Expression length')
    tree=ast.parse(expr,mode='eval')
    if len(list(ast.walk(tree)))>120:raise ValueError('Expression too complex')
    used=set()
    def compile_node(n):
        if isinstance(n,ast.Name) and n.id in features:
            used.add(n.id)
            return lambda x:x[n.id]
        if isinstance(n,ast.Constant) and type(n.value) in (int,float) and abs(n.value)<=1000:
            return lambda x:float(n.value)
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.USub):
            a=compile_node(n.operand)
            return lambda x:-a(x)
        if isinstance(n,ast.BinOp) and type(n.op) in OPS:
            op=OPS[type(n.op)]
            a,b=compile_node(n.left),compile_node(n.right)
            return lambda x:op(a(x),b(x))
        if isinstance(n,ast.Call) and not n.keywords and isinstance(n.func,ast.Name) and n.func.id in CALL:
            f=CALL[n.func.id]
            if len(n.args)!=(1 if f is abs else 2):raise ValueError('Arity')
            args=list(map(compile_node,n.args))
            return lambda x:f(*(a(x) for a in args))
        raise ValueError('Illegal score expression')
    function=compile_node(tree.body)
    if len(used)<2:raise ValueError('Use at least two features')
    def evaluate(**values):
        y=function(values)
        if not math.isfinite(y):raise ValueError('Nonfinite score')
        return y
    return evaluate


def parse_program(node,reply):
    if not reply['approve'] or reply['files']:raise ValueError('Unapproved operator')
    actions,expression=reply['assumptions'][:2]
    actions=actions.strip().split(',')
    if not set(actions)<=set(node['choices'].split(',')) or len(set(actions))!=len(actions):
        raise ValueError('Unrecognized action')
    variables=node['features'].split()
    score=score_function(expression,variables)
    for v in (0.,1.,10.):score(**dict.fromkeys(variables,v))
    return {'actions':actions,'expression':expression,'features':variables}
