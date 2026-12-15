"""Adversarial snapshots for the generated second-generation functions."""
import unittest
import itertools
from milp_lab.evolution_kernel import compile_algorithm,valid_cut
from milp_lab.operator_study import ROOT,read_json

RUN=ROOT/'runs/evolution/20261214-111524-43ad8e'
@unittest.skipUnless((RUN/'mutant.json').exists(),'Requires second-generation algorithms')
class GeneratedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.functions={k:compile_algorithm(k,src) for k,src in read_json(RUN/'mutant.json')['programs'].items()}

    def test_implications(self):
        propagate=self.functions['prop']
        for coefs in itertools.product([-1,1],repeat=3):
            for bounds in itertools.product([(0,0),(1,1),(0,1)],repeat=3):
                rows=[(k,a,*bounds[k]) for k,a in enumerate(coefs)]
                for rhs in [-1,0,1,2]:
                    completions=[v for v in itertools.product([0,1],repeat=3) if
                        sum(x*a for x,a in zip(v,coefs))<=rhs and all(l<=x<=h for x,(l,h) in zip(v,bounds))]
                    fixes=propagate(rows,rhs)
                    for k,x in fixes:
                        self.assertTrue(all(y[k]==x for y in completions))
                    if completions:
                        for k,(l,h) in enumerate(bounds):
                            values={v[k] for v in completions}
                            if l!=h and len(values)==1:self.assertIn((k,next(iter(values))),fixes)
    def test_separation(self):
        sepa=self.functions['sepa']
        seen=0
        for x,y,z,u,v,w in itertools.product([0.,.2,.5,1.],repeat=6):
            if x+y+z>1 or not u<=v<=w or x>u or y>v or z>w:continue
            rows=[(2,x,u),(4,y,v),(8,z,w)]
            cut=sepa(rows)
            self.assertTrue(valid_cut(rows,cut))
            if x+y>v+1e-7 or x+y+z>w+1e-7:
                terms,rhs=cut
                self.assertGreater(sum(a*xx+b*bb for t,a,b in terms for j,xx,bb in rows if j==t),rhs)
                seen+=1
        self.assertGreater(seen,0)
    def test_candidate_membership(self):
        f=self.functions['branch']
        for slack in [-2,0,2]:
            rows=[(k,i,j,t,1,.5,.8,.3,.6,slack) for k,i,j,t in [(11,0,1,3),(27,1,2,3),(49,1,0,3),(99,4,5,1)]]
            self.assertIn(f(rows),[11,27,49,99])
