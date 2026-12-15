"""Run with python3 -m value.test after training."""
import unittest
import torch
from simulator import State, Network, replay
from scale.suite import check
from v2.data import read
from v3.infer import run, WEIGHTS, load
from .search import solve
from .critic import features, load_value


class TestSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.actor=load(WEIGHTS)
        cls.value=load_value()
        cls.refs=read('data','val')

    def test_bound(self):
        for row in self.refs:
            st=State(Network(row['spec']))
            for sent in row['schedule']:
                low,_=features(st)
                self.assertLessEqual(st.t+low,len(row['schedule']))
                st.step(sent)
            self.assertEqual(features(st)[0],0)

    def test_zero_budget_and_improvement(self):
        for row in self.refs:
            spec=row['spec']
            original=run(self.actor,spec)
            incumbent,_=solve(self.actor,self.value,spec,steps=4,budget_ms=0)
            self.assertEqual(original,incumbent)
            new,meta=solve(self.actor,self.value,spec,steps=4,width=2)
            self.assertLessEqual(len(new),len(original))
            self.assertGreaterEqual(len(new),len(row['schedule']))
            if meta['certified']:
                self.assertEqual(len(new),len(row['schedule']))
            check(spec,new)
            replay(Network(spec),new)

    def test_in_flight(self):
        spec=dict(nodes=2,chunks=1,links=[[0,1,1,3],[1,0,1,3]])
        plan,meta=solve(self.actor,self.value,spec)
        self.assertEqual(len(plan),3)
        self.assertEqual(plan[1:],[[],[]])
        self.assertTrue(meta['certified'])
        self.assertEqual(meta['expanded'],0)


if __name__=='__main__':
    unittest.main()
