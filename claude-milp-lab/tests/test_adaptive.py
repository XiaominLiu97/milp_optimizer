"""V6 accounting, dynamic policy and admissibility regression cases."""
import unittest,sys
from pathlib import Path
from milp_lab.adaptive_team import validate
from milp_lab.adaptive_study import ARMS,stats,BASE,read_json,instrument,variants,nominee
from milp_lab.hard_report import interval

class AdaptiveTests(unittest.TestCase):
    def test_model_instrumented_only(self):
        self.assertEqual(instrument().replace("'depth':model.getMaxDepth(),",''),(BASE/'solve.py').read_text(encoding='utf8'))
        self.assertEqual(variants('second','joint')['open'],['second_open','joint'])
    def test_gates(self):
        for code in ('return 0','return 99','return 1.5','return 3'):
            with self.assertRaises(ValueError):validate('trigger','def propose(rows): '+code)
        validate('trigger','def propose(rows):\n    if rows[0][1] > 2: return 0\n    return 1','def propose(rows): return 0')
        with self.assertRaises(ValueError):validate('sepa','def propose(rows): return {1:3}','def propose(rows): return {}')
    def test_cost_and_depth(self):
        rows=[dict(instance_id=i,seed=seed,profile=k,depth=0 if i=='a' else 3,nodes=5,lp_iterations=14,
            pipeline_seconds=duration,status='optimal',feasible=True,verification_errors=[],operator_stats={})
            for i in ('a','b') for seed in (1,2) for k,duration in [('fixed',4),('open',8),('adaptive',2)]]
        summary=stats(rows)
        self.assertAlmostEqual(summary['adaptive']['reward'],2)
        self.assertEqual(summary['open']['trees'],2)
        self.assertEqual(nominee(summary),'adaptive')
        for bound in interval(rows,'adaptive'):self.assertAlmostEqual(bound,2)
        rows[-1].update(status='timelimit',time_limit=5,preparation_seconds=0)
        self.assertEqual(stats(rows)['adaptive']['lost'],1)
    def test_policy_state(self):
        try:import pyscipopt
        except ImportError:self.skipTest('WSL')
        sys.path.insert(0,str(BASE))
        try:from milp_lab.adaptive_callbacks import Policy
        finally:sys.path.pop(0)
        class Context:
            arcs={0:{1:(1,1,1)}};chunks=2;h=10
        class Model:
            def getNSols(self):return 0
            def getDepth(self):return 3
            def getNNodes(self):return 9
            def getNLPIterations(self):return 500
        p=Policy(Context(),'sepa',lambda rows:1 if rows[0][15]==0 else 0)
        counts=dict(actions=0,enabled=0,skipped=0,tree_enabled=0,tree_skipped=0,opportunities=0,trace=[])
        self.assertEqual(p.decide(Model(),counts,4),1)
        counts['actions']+=1
        self.assertEqual(p.decide(Model(),counts,4),1)
        self.assertEqual(p.decide(Model(),counts,4),0)
        self.assertEqual(counts['tree_skipped'],1)
        self.assertEqual(counts['enabled'],2)
        self.assertEqual(counts['trace'][-1][-1],0)
