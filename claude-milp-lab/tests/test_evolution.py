import itertools,json,unittest
from milp_lab.evolution_kernel import compile_algorithm,valid_bound,valid_cut
from milp_lab.evolution_study import plan,passed,ROOT,generation_names,shortlist
from milp_lab.worker import load_module
from milp_lab.operator_study import instance,accelerator,SOURCE,same_quality
try:import pyscipopt
except ImportError:pyscipopt=None

PROGRAMS={'prop':"""def propose(rows,rhs):
    fixes=[]
    for k,a,lb,ub in rows:
        if lb==ub:
            continue
        m=0
        for i,b,l,u in rows:
            if i!=k:
                m+=min(b*l,b*u)
        if m>rhs:
            fixes.append((k,1))
        elif m+a>rhs:
            fixes.append((k,0))
    return fixes""",
'sepa':"""def propose(rows):
    terms=[]
    for t,x,b in rows:
        terms.append((t,1,0))
    terms.append((rows[-1][0],0,-1))
    return terms,0""",
'branch':"""def propose(rows):
    return rows[0][0]"""}

class KernelTests(unittest.TestCase):
    def test_checks(self):
        for text in ['import sys','return open(1)','return rows.__class__','while True: pass','return eval(rows)','return [1]*10000000','return globals()']:
            with self.assertRaises(ValueError):compile_algorithm('branch','def propose(rows):\n    '+text)
        for k,src in PROGRAMS.items():compile_algorithm(k,src)
    def test_cut_exhaustive(self):
        rows=[(1,.3,.3),(4,.4,.4)]
        for a,b,c,d,e in itertools.product(range(-2,3),repeat=5):
            brute=all(a*x+b*y+c*u+d*v<=e for x,y,u,v in itertools.product((0,1),repeat=4)
                      if y<=v and x<=y and u<=v and x+u<=1)
            self.assertEqual(valid_cut(rows,([(1,a,b),(4,c,d)],e)),brute)
    def test_bound(self):
        row=[(0,1,1,1),(1,-1,0,1)]
        self.assertTrue(valid_bound(row,0,1,1))
        self.assertFalse(valid_bound(row,0,1,0))
    def test_plan(self):
        d=plan()
        self.assertEqual(generation_names(4),['seed','mutant','gen3','gen4'])
        self.assertEqual(plan(3)['generations'],['seed','mutant','gen3'])
        self.assertEqual([len(d[k]) for k in ['train','validation','configuration_test','topology_test']],[24,6,15,3])
        self.assertFalse(passed(dict(count=1,cases=[{'errors':0}],geo=1.3,worst=.7,wins=1,seed_geos={'0':1.3}),d['gate']))
        inputs={json.dumps(x['params'],sort_keys=True) for k in ['train','validation','configuration_test','topology_test'] for x in d[k]}
        self.assertEqual(len(inputs),48)
        def collect(v):
            if isinstance(v,dict):
                if 'TopologyParams' in v and 'InstanceParams' in v:
                    yield json.dumps(v,sort_keys=True)
                for x in v.values():yield from collect(x)
            if isinstance(v,list):
                for x in v:yield from collect(x)
        previous=ROOT/'runs/operators/20261214-105446-b9d279'
        for source in (SOURCE,previous,previous/'projection'):
            path=source/'plan.json'
            if path.exists():self.assertTrue(inputs.isdisjoint(collect(json.loads(path.read_text(encoding='utf8')))))
    def test_multigeneration(self):
        data={}
        for j,g in enumerate(generation_names(4)):
            data[g]={'bare':dict(geo=1),g+'.prop':dict(count=1,cases=[dict(errors=0)],geo=1+j/10,
                      effects={'prop':dict(actions=1,inferences=2,rejected=0)})}
        self.assertEqual(shortlist(data),['gen4.prop','gen3.prop'])
        data['gen4']['gen4.prop']['effects']['prop']['rejected']=1
        self.assertEqual(shortlist(data),['gen3.prop','mutant.prop'])

    @unittest.skipUnless(pyscipopt,'SCIP only')
    def test_callbacks(self):
        engine=accelerator(SOURCE/'bundle')
        callbacks=load_module(ROOT/'milp_lab/evolution_callbacks.py')
        inv=load_module(ROOT/'milp_lab/compact_inventory.py')
        for q in [(2,11,1.06,170),(1,10,.83,268),(2,11,1.37,59)]:
            c,h,b,l=q
            p=instance('smoke','Mesh',size=3,chunks=c,epochs=h,bandwidth=b,latency=l)['params']
            meta=engine.module.describe(p)
            m,lift,n=inv.build(meta,p)
            stats=callbacks.install(m,p,meta,PROGRAMS,list(PROGRAMS))
            m.setParam('limits/time',6.)
            m.optimize()
            print(m.getStatus(),stats,flush=True)
            self.assertFalse(any(v['errors'] for v in stats.values()))
            m.freeProb()
