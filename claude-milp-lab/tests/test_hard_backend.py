import unittest,itertools,json,random
from pathlib import Path
from milp_lab.hard_study import metrics,plan,ARMS,nominate
from milp_lab.backend_team import admit
from milp_lab.evolution_kernel import compile_algorithm

class TestHard(unittest.TestCase):
    def test_archived_agents(self):
        agentdir=Path('runs/hard-backend/20261214-115418-8ed14c/agents')
        if not (agentdir/'second_prop/response.json').exists():self.skipTest('Optional V5 archive')
        def kernel(key):
            src=json.loads((agentdir/key/'response.json').read_text(encoding='utf8'))['files'][0]['content']
            kind=key.split('_')[1]
            admit(kind,src)
            return compile_algorithm('partition' if kind=='sepa' else kind,src)
        for gen in ['first','second']:
            prop=kernel(gen+'_prop')
            branch=kernel(gen+'_branch')
            sepa=kernel(gen+'_sepa'+('_retry5' if gen=='first' else ''))
            rng=random.Random(4105)
            for trial in range(400):
                n=rng.randint(2,7)
                rows=[(j,rng.choice([-3,-1,1,2]),*rng.choice([(0,1),(0,0),(1,1)])) for j in range(n)]
                rhs=rng.randrange(-3,5)
                forced=prop(rows,rhs)
                for x in itertools.product(*(range(l,u+1) for _,_,l,u in rows)):
                    if sum(c*x[j] for j,c,l,u in rows)<=rhs:
                        self.assertTrue(all(x[j]==v for j,v in forced))
                cands=[(2*j+1,j%2,(j+1)%2,j,1,1.7,rng.random(),rng.random()/2,rng.random(),n-j-1) for j in range(n)]
                self.assertIn(branch(cands),{r[0] for r in cands})
                arcs=[(j,j+1,j,j+1,rng.random(),0,n,n) for j in range(n)]
                labels=sepa(arcs)
                self.assertTrue(all(type(k)==type(v)==int for k,v in labels.items()))
                labels.update({0:-1,n:n})
                self.assertTrue(any(t>labels.get(u,-1) and a<=labels.get(v,-1) for u,v,t,a,*_ in arcs))

    def test_metrics(self):
        rows=[]
        for k,cost in zip(ARMS,[12,6,4,12,2,6,4,2]):
            rows.append(dict(instance_id='m',seed=1,profile=k,status='optimal',feasible=True,verification_errors=[],
                 operator_stats={},pipeline_seconds=cost,lp_iterations=0,nodes=1))
        m=metrics(rows)
        self.assertAlmostEqual(m['prop+sepa']['interaction'],1)
        self.assertAlmostEqual(m['prop+sepa']['vs_single'],2)
        self.assertAlmostEqual(m['prop+sepa']['marginals']['prop'],2)
        rows[1].update(status='timelimit',time_limit=12,preparation_seconds=0)
        m=metrics(rows)
        self.assertEqual(m['prop']['speed'],None)
        self.assertAlmostEqual(m['prop']['reward'],.5)
        self.assertEqual(m['prop']['lost'],1)
        self.assertNotEqual(nominate(m),'prop')
    def test_shortcuts(self):
        with self.assertRaises(ValueError):admit('sepa','def propose(rows): return {}')
        with self.assertRaises(ValueError):admit('branch','def propose(rows): return -1')
        with self.assertRaises(ValueError):admit('prop','def propose(rows,rhs): return [(1,0)]')
    def test_paths(self):
        try:from pyscipopt import Model
        except ImportError:self.skipTest('WSL only')
        import sys
        from milp_lab.hard_pool import BASE
        sys.path.insert(0,str(BASE))
        try:from milp_lab.hard_callbacks import crossing
        finally:sys.path.pop(0)
        for labels in itertools.product(range(-1,6),repeat=2):
            for a,b in itertools.combinations(range(1,5),2):
                arcs=[(0,1,0,1,'x'),(1,2,a,a+1,'y'),(2,3,b,b+1,'z'),(1,3,2,3,'q')]
                cut=crossing(arcs,{1:labels[0],2:labels[1],0:9,3:-1},0,3,5)
                self.assertTrue(set(cut)&set('xyz'))
                self.assertTrue(set(cut)&set('xq'))
        self.assertEqual(crossing(arcs,{1:2},0,3,5),['x','z'])
    def test_pool(self):
        try:import pyscipopt
        except ImportError:self.skipTest('WSL only')
        path=Path('runs/hard-pools/20261214-v5')
        if not (path/'extra.jsonl').exists():self.skipTest('No pilot archive')
        d=plan(path)
        p=d['splits']
        print({k:len(v) for k,v in p.items()},d['duplicates'])
        keys=[x['discrete'] for v in p.values() for x in v]
        self.assertEqual(len(set(keys)),len(keys))
        self.assertTrue(set(d['screen'])<={x['id'] for x in p['train']})
        self.assertTrue(all(len(p[k])>=n for k,n in [('train',24),('test',18)]))
