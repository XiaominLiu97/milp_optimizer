import json
import unittest

from milp_lab.operator_report import audit,breakdown
from milp_lab.operator_study import ROOT,plan,fit,passed,SPLITS,make_actions,screen_selection
from milp_lab.projection_study import plan as projected_plan
from milp_lab.scip_selector import CATEGORICAL,NUMERIC,choose_profile
from milp_lab.storage import read_json

RUN=ROOT/'runs/operators/20261214-105446-b9d279'

class OperatorStudy(unittest.TestCase):
    def test_full_split(self):
        d=plan()
        self.assertEqual([len(d[k]) for k in ('training',*SPLITS)],[24,6,14,3])
        groups=[d[k] for k in ('training',*SPLITS)]+list(projected_plan().values())
        self.assertEqual(len({json.dumps(i['params'],sort_keys=True) for g in groups for i in g}),69)
        self.assertFalse({x['params']['TopologyParams']['name'] for x in d['training']}&
                         {x['params']['TopologyParams']['name'] for x in d['topology_test']})
        self.assertTrue(set(d['screen_ids'])<={i['id'] for i in d['training']})

    def test_no_inactive_winner(self):
        choices={'inactive':dict(operators=['branch']),'active':dict(operators=['prop'])}
        rows=[dict(status='infeasible',profile=k,pipeline_seconds=n+1,
              operator_stats={v['operators'][0]:dict(errors=0,actions=n)}) for n,(k,v) in enumerate(choices.items())]
        self.assertEqual(screen_selection(rows,choices,3)[1],['active'])
        rows[1]['operator_stats']['prop']['errors']=1
        with self.assertRaises(ValueError):screen_selection(rows,choices,3)

    def test_training_selection(self):
        plan=dict(training=[dict(id=i) for i in 'ab'],pairs=[['a','b']],train_seeds=[1,2])
        vector=dict.fromkeys(CATEGORICAL+NUMERIC,1)
        vector['discrete']='trained'
        base=dict(solver_version='a',enabled=False)
        rows=[]
        for key in 'ab':
            for seed in [1,2]:
                for k in ['v2','milp.prop']:
                    rows.append(dict(stage='train',instance_id=key,seed=seed,profile=k,
                        features=vector,selection=dict(profile='default'),status='optimal',objective=0,
                        feasible=True,verification_errors=[],pipeline_seconds=3 if k=='v2' else 2,
                        operator_stats={'prop':dict(actions=3,errors=0)} if k!='v2' else {}))
        def train():
            return fit(rows,plan,make_actions(['prop','presol']),['milp.prop'],base)
        selector=train()
        self.assertEqual(choose_profile(selector,vector)['operators'],['prop'])
        for update in [dict(discrete='new'),dict(chunks=4),dict(nodes=9)]:
            self.assertEqual(choose_profile(selector,{**vector,**update})['operators'],[])
        rows[-1]['operator_stats']['prop']['actions']=0
        self.assertFalse(train()['certificates'])
        rows[-1]['stage']='validation'
        with self.assertRaises(ValueError):train()
        self.assertFalse(passed(dict(cases=[],geo=1.5,enabled=0),True))

    @unittest.skipUnless((RUN/'audit.json').exists(),'requires measured trial')
    def test_actual_audit(self):
        a,r=audit(RUN)
        self.assertEqual(a,read_json(RUN/'audit.json'))
        self.assertEqual(a['experiments'],346)
        self.assertEqual(a['callback_errors'],0)
        self.assertFalse(a['eligible'])
        self.assertEqual(len(breakdown(RUN,r)['beta']),47)
        self.assertEqual(read_json(RUN/'projection/audit.json')['experiments'],132)
