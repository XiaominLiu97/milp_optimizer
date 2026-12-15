import itertools
import sys
import unittest
from pathlib import Path
from milp_lab.operator_dsl import score_function
from milp_lab.backend_tuning import instance
from milp_lab.joint_pipeline import accelerator,ROOT
from milp_lab.storage import read_json
from milp_lab.worker import load_module

try:
    import pyscipopt as sc
except ImportError:
    sc=None


class Grammar(unittest.TestCase):
    def test_no_python(self):
        for expr in ('x.__class__','__import__("sys")','x**y','x[y]','lambda:1','max(x,y,2)','1','x+z'):
            with self.assertRaises(ValueError):score_function(expr,['x','y'])
        self.assertEqual(score_function('x+y/0',['x','y'])(x=2,y=3),2)


@unittest.skipUnless(sc,'Requires WSL SCIP')
class PluginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ops=load_module(ROOT/'milp_lab/teccl_plugins.py')
        cls.engine=accelerator(ROOT/'runs/joint/20261214-104331-872941/bundle')
        nodes=read_json(ROOT/'teams/operators-v3.json')['nodes']
        cls.programs={k:dict(actions=nodes[k]['choices'].split(','),features=nodes[k]['features'].split(),
            expression='+'.join(nodes[k]['features'].split()[:2])) for k in cls.ops.CLASSES}

    def test_graph_switch_instant(self):
        params=instance('a','NDv2',size=1,epochs=8,latency=20)['params']
        meta=self.engine.module.describe(params)
        arcs=self.ops.graph(meta,params)
        self.assertEqual(next(iter(arcs[0].values()))[0],0)

    def test_real_combined_and_control(self):
        for top,size,bw,lat in [('Mesh',2,.78,210),('DGX1',1,1.25,110),('NDv2',1,1.2,610),('Mesh',3,1.07,170)]:
            p=instance('a',top,size=size,chunks=2 if size==3 else 1,epochs=11 if size==3 else 8,bandwidth=bw,latency=lat)['params']
            ref,_=self.engine.solve(p,8,0,mode='original',warm_start='off')
            m=self.engine.module.build_model(p)
            m.hideOutput()
            m.setParam('limits/time',8.)
            stats=self.ops.install(m,p,self.engine.module.describe(p),self.programs,list(self.programs))
            m.optimize()
            print(top,stats,flush=True)
            self.assertEqual(str(m.getStatus()),ref['status'])
            if ref['status']=='optimal':self.assertAlmostEqual(m.getObjVal(),ref['objective'],places=5)
            self.assertTrue(stats['presol']['actions'])
            if size==3:self.assertTrue(stats['heur']['calls'])
            self.assertFalse(any(s['errors'] for s in stats.values()))
            m.freeProb()

    def test_prefix_proof_enumeration(self):
        for sender in itertools.product((0,1),repeat=4):
            if tuple(sorted(sender))!=sender:continue
            for flow in itertools.product((0,1),repeat=4):
                if sum(flow)>1 or any(x>y for x,y in zip(flow,sender)):continue
                self.assertTrue(all(sum(flow[:k+1])<=sender[k] for k in range(4)))
