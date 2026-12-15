import unittest
from milp_lab.backend_tuning import make_plan,compare,score,combinations
from milp_lab.worker import validate_settings


def row(case,seed,seconds,status='optimal',objective=1):
    return {'instance_id':case,'seed':seed,'pipeline_seconds':seconds,'solve_seconds':seconds*.8,
            'preparation_seconds':seconds*.2,'status':status,'objective':objective,
            'feasible':status=='optimal','verification_errors':[]}


class BackendTuningTests(unittest.TestCase):
    def test_split_by_topology_and_no_duplicate_inputs(self):
        import json
        p=make_plan();sets=[]
        for split in ('training','validation','topology_test'):
            sets.append({c['params']['TopologyParams']['name'] for c in p[split]})
        self.assertFalse(sets[0]&sets[1] or sets[0]&sets[2] or sets[1]&sets[2])
        cases=sum((p[s] for s in ('training','validation','topology_test','configuration_test')),[])
        self.assertEqual(len(cases),len({json.dumps(c['params'],sort_keys=True) for c in cases}))
        for profile in p['profiles'].values():validate_settings(profile)

    def test_timeouts_are_not_speedups_and_wrong_optima_fail_gate(self):
        gate=make_plan()['gate'];base=[row('a',0,4),row('b',0,6)]
        good=[row('a',0,2),row('b',0,3)]
        self.assertTrue(compare(base,good,gate)['accepted'])
        bad=[row('a',0,.1,'timelimit'),row('b',0,3)]
        r=compare(base,bad,gate);self.assertFalse(r['accepted'])
        self.assertIsNone(r['cases'][0]['speedup']);self.assertEqual(len(r['unresolved_pairs']),1)
        bad=[row('a',0,2,objective=2),row('b',0,3)]
        self.assertTrue(compare(base,bad,gate)['quality_mismatches'])
        self.assertGreater(score([row('a',0,.01,'timelimit')],6),score([row('a',0,5)],6))

    def test_pair_alignment_and_joint_settings(self):
        with self.assertRaises(ValueError):compare([row('a',0,1)],[row('b',0,1)])
        profiles={'default':{},'a':{'x':1},'b':{'x':2},'c':{'y':3}}
        joint=combinations(list(profiles),profiles)
        self.assertNotIn('joint_a_b',joint);self.assertEqual(joint['joint_a_c'],{'x':1,'y':3})

if __name__=='__main__':unittest.main()
