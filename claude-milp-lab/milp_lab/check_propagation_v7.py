"""Exhaustively verify learned propagation on small prefix rows, including contradictions."""
from itertools import product
from pathlib import Path
import sys
from .evolution_kernel import compile_algorithm
from .storage import read_json,write_json

def verify(src):
    fn=compile_algorithm('prop',src)
    total=forced=missed=contradictions=0
    for sends in range(1,7):
        for bounds in product(((0,0),(0,1),(1,1)),repeat=sends+1):
            rows=[(j,1 if j<sends else -1,*b) for j,b in enumerate(bounds)]
            allowed=[range(l,u+1) for l,u in bounds]
            solutions=[a for a in product(*allowed) if sum(a[:-1])<=a[-1]]
            guesses=set(fn(rows,0))
            total+=1
            if not solutions:
                contradictions+=1
                continue
            truth={(j,solutions[0][j]) for j,(l,u) in enumerate(bounds) if l<u and len({x[j] for x in solutions})==1}
            if not guesses<=truth:raise ValueError((rows,guesses-truth))
            missed+=len(truth-guesses)
            forced+=len(guesses)
    return dict(rows=total,contradictions=contradictions,forced=forced,missed=missed)

if __name__=='__main__':
    run=Path(sys.argv[1])
    summary={gen:verify(read_json(run/'agents'/(gen+'_review')/'context.json')['programs']['prop'])
            for gen in ('first','second')}
    print(summary)
    write_json(run/'propagation-proof-tests.json',summary)
