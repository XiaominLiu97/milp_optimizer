import unittest
from pathlib import Path
from milp_lab.codesign_study import ARMS,OPS,variants,source,feedback,read_json
from milp_lab.codesign_team import IDS,admit,MILP,BACK
from milp_lab.hard_study import cost
from milp_lab.hard_report import interval

class CodesignTests(unittest.TestCase):
    def test_teams(self):
        nodes=read_json(Path('teams/codesign-v7.json'))['nodes']
        self.assertEqual((len(MILP),len(BACK),len(nodes)),(5,6,13))
        self.assertEqual(set(nodes),set(IDS)|{'lead','review'})
        self.assertEqual(set(OPS),set(BACK)-{'trigger'})
        self.assertEqual(ARMS,dict(fixed=[],milp=[],scip=OPS,joint=OPS))
        self.assertEqual(variants('second')['joint'],['second','joint'])
        compile(source(),'solve.py','exec')
    def test_contracts(self):
        for k,body in [('form','return [9]'),('pack','return {2:2}'),('project','return []'),('presol','return [0.4]'),('heur','return []'),('branch','return -1')]:
            with self.assertRaises(ValueError):admit(k,'def propose(rows): '+body)
        for k,body in [('form','return [4,5]'),('pack','return {2:1}'),('project','return [2]'),('heur','return 1')]:
            src='def propose(rows): '+body
            self.assertEqual(admit(k,src),src)
            with self.assertRaises(ValueError):admit(k,src+' ',src)
    def test_rewards(self):
        rows=[dict(instance_id='private',seed=i,profile=k,depth=1,nodes=5,lp_iterations=14,
            pipeline_seconds=sec,preparation_seconds=.2,n_vars=2,n_cons=3,status='optimal',feasible=True,
            verification_errors=[],operator_stats={},model_stats={})
            for i in (1,2) for k,sec in [('fixed',8),('milp',4),('scip',6),('joint',2)]]
        scores=feedback(rows)
        self.assertNotIn('private',str(scores))
        self.assertAlmostEqual(scores['backend_incremental'],2)
        self.assertAlmostEqual(scores['model_incremental'],3)
        self.assertAlmostEqual(interval(rows,'joint')[0],4)
        self.assertEqual(cost(dict(rows[0],status='timelimit',time_limit=7)),14.2)

if __name__=='__main__':unittest.main()
