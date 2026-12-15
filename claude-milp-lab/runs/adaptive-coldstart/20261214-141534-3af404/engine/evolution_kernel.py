"""Restricted numeric Python algorithms. Never expose a solver object to generated code."""
import ast
import math
import operator

SAFE=dict(abs=abs,min=min,max=max,len=len,int=int,float=float,round=round)
OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,
     ast.FloorDiv:operator.floordiv,ast.Mod:operator.mod}
ALLOWED=(ast.Module,ast.FunctionDef,ast.arguments,ast.arg,ast.Return,ast.Assign,ast.AugAssign,
    ast.If,ast.For,ast.Break,ast.Continue,ast.Expr,ast.BoolOp,ast.And,ast.Or,ast.Not,
    ast.UnaryOp,ast.USub,ast.UAdd,ast.BinOp,*OPS,ast.Compare,ast.Eq,ast.NotEq,ast.Gt,ast.GtE,
    ast.Lt,ast.LtE,ast.In,ast.NotIn,ast.Is,ast.IsNot,ast.Name,ast.Load,ast.Store,ast.Subscript,
    ast.List,ast.Tuple,ast.Dict,ast.Constant,ast.Call,ast.Attribute)

def numeric(op,x,y):
    if type(x) not in (int,float,bool) or type(y) not in (int,float,bool):raise ValueError('Numbers only')
    ans=OPS_BY_NAME[op](x,y)
    if not abs(ans)<=1e40:raise ValueError('Overflow')
    return ans

OPS_BY_NAME={k.__name__:fn for k,fn in OPS.items()}

class Safety(ast.NodeTransformer):
    def visit_BinOp(self,n):
        self.generic_visit(n)
        return ast.Call(ast.Name('_numeric',ast.Load()),[ast.Constant(type(n.op).__name__),n.left,n.right],[])
    def visit_AugAssign(self,n):
        if not isinstance(n.target,(ast.Name,ast.Subscript)):raise ValueError('Augmented target')
        prior=ast.parse(ast.unparse(n.target),mode='eval').body
        return self.visit(ast.Assign([n.target],ast.BinOp(prior,n.op,n.value)))
    def visit_For(self,n):
        self.generic_visit(n)
        n.body.insert(0,ast.Expr(ast.Call(ast.Name('_tick',ast.Load()),[],[])))
        return n

def valid_cut(rows,cut):
    # Enumerate every persistent sender state and at most one send after availability.
    terms,b=cut
    if type(b)!=int or abs(b)>64 or type(terms)!=list or len(terms)>len(rows)*2:return False
    if not terms:return b>=0
    times=[x[0] for x in rows]
    coef={t:[0,0] for t in times}
    for t,a,c in terms:
        if any(type(y)!=int or abs(y)>64 for y in (a,c)) or type(t)!=int or t not in coef:return False
        coef[t][0]+=a
        coef[t][1]+=c
    if b<0:return False
    total=best=0
    for t in reversed(times):
        a,c=coef[t]
        total+=c
        best=max(best,a)
        if total+best>b:return False
    return True

def valid_bound(rows,rhs,k,v):
    if type(k)!=int or type(v) not in (int,bool) or v not in (0,1):return False
    if not any(row[0]==k for row in rows):return False
    return sum(a*(1-v if j==k else (lo if a>0 else hi)) for j,a,lo,hi in rows)>rhs

def compile_algorithm(kind,source):
    if len(source)>4500:raise ValueError('Oversize')
    tree=ast.parse(source)
    nodes=list(ast.walk(tree))
    if len(nodes)>620 or any(not isinstance(n,ALLOWED) for n in nodes):raise ValueError('Unsupported Python syntax')
    if len(tree.body)!=1 or sum(isinstance(n,ast.FunctionDef) for n in nodes)!=1:raise ValueError('One function only')
    fn=tree.body[0]
    args=fn.args
    if (fn.name!='propose' or fn.decorator_list or fn.returns or args.defaults or args.kwonlyargs or
        args.vararg or args.kwarg or args.posonlyargs or any(a.annotation for a in args.args) or
        len(args.args)!=(2 if kind=='prop' else 1)):raise ValueError('Wrong signature')
    public=set(SAFE)|{'range'}
    local={n.id for n in nodes if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}|{a.arg for a in args.args}
    if local&public or any(n.startswith('_') for n in local):raise ValueError('Reserved name')
    for n in nodes:
        if isinstance(n,ast.Name) and n.id not in local|public:raise ValueError('Unknown name '+n.id)
        if isinstance(n,ast.Constant) and n.value is not None and (type(n.value) not in (int,float,bool) or not abs(n.value)<=1e14):raise ValueError('Numeric constants only, magnitude <=1e14')
        if isinstance(n,ast.Attribute) and n.attr not in ('append','get'):raise ValueError('Illegal method')
        if isinstance(n,ast.Call) and not (isinstance(n.func,ast.Attribute) or isinstance(n.func,ast.Name) and n.func.id in public):raise ValueError('Illegal call')
    ticks=0
    def tick():
        nonlocal ticks
        ticks+=1
        if ticks>24000:raise ValueError('Iteration budget')
    def bounded(*args):
        r=range(*args)
        if len(r)>4096:raise ValueError('Range budget')
        return r
    env={'__builtins__':{},**SAFE,'range':bounded,'_numeric':numeric,'_tick':tick}
    exec(compile(ast.fix_missing_locations(Safety().visit(tree)),'<numeric operator>','exec'),env)
    def run(rows,*args):
        nonlocal ticks
        ticks=0
        return env['propose'](tuple(rows),*args)
    try:
        if kind=='prop':
            for rows,rhs in [([(0,1,1,1),(1,-1,0,1)],0), ([(0,1,1,1),(1,1,0,1)],1)]:
                if not all(valid_bound(rows,rhs,k,v) for k,v in run(rows,rhs)):raise ValueError('Unsound bound: x-y<=0 with x=1 forces y=1, not 0. For a<0 minimum uses upper bound.')
        if kind=='sepa':
            for rows in [[(1,.3,.3),(2,.4,.4)],[(0,0.,1.),(1,.3,1.)]]:
                if not valid_cut(rows,run(rows)):raise ValueError('Invalid cut, return actual times rows[j][0], not j. Times may start above zero.')
        if kind=='branch' and run([(3,0,1,2,1,1.2,.4,.4,.5,3)])!=3:raise ValueError('Must return eligible id')
    except Exception as exc:raise ValueError(str(exc)) from exc
    return run
