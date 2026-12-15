import ast
from itertools import product
import json
from pathlib import Path
import unittest

from milp_lab.joint_design import actions, domains, evaluate, fit, permitted, plan
from milp_lab.joint_pipeline import feedback, gate, verify, same_route
from milp_lab.joint_portfolio import pool
from milp_lab.scip_selector import choose_profile

ROOT=Path(__file__).resolve().parents[1]


def fixture():
    design=plan()
    design['training']=design['training'][:2]
    options=actions({'default':{},'lean':{'presolving/maxrounds':5},'scores':{}})
    rows=[]
    for item,seed,key in product(design['training'],design['train_seeds'],options):
        meta=dict(nodes=2,capacity=[[0,500],[500,0]],epoch_duration=.001,num_epochs=10,
                  switch_indices=[],alpha=[[0,0],[0,0]],objective_type=3)
        seconds={'reference':5,'default':4,'ref+lean':3,'milp+lean':2,'ref+scores':1,'milp+scores':1}[key]
        rows.append(dict(stage='refine',instance_id=item['id'],seed=seed,profile=key,status='optimal',
                         feasible=True,verification_errors=[],objective=-1,pipeline_seconds=seconds,
                         effective_topology=meta,policy_stats={},nodes=0,solve_seconds=1))
    return design,options,rows


class JointTests(unittest.TestCase):
    def test_distance_roundoff_does_not_relax_decisions(self):
        x=dict(profile='default',settings={},max_distance=.16434379355985346)
        self.assertTrue(same_route(x,{**x,'max_distance':.16434379355985343}))
        self.assertFalse(same_route(x,{**x,'profile':'milp+lean'}))
        self.assertFalse(same_route(x,{**x,'max_distance':.1644}))

    def test_regions_never_launch_an_online_race(self):
        d,p,r=fixture()
        a=fit(r,d,p,'10')
        b=fit([{**x,'pipeline_seconds':.7} if x['profile']=='ref+lean' else x for x in r],d,p,'10')
        merged={'version':2,'regions':[a,b],'enabled':True}
        v=a['examples'][0]['features']
        self.assertEqual(choose_profile(merged,v)['profile'],'ref+lean')
        self.assertEqual(choose_profile(merged,{**v,'nodes':100})['profile'],'default')
        b['enabled']=False
        self.assertEqual(choose_profile(merged,v)['profile'],'milp+lean')

    def test_pooled_training_provenance_if_available(self):
        for report in (ROOT/'runs/joint').glob('*/regions.json'):
            path=report.parent
            if not (path/'freeze.json').exists():continue
            source=path.parent/json.loads((path/'search.json').read_text(encoding='utf8'))['source']
            d,r,p,_=pool(source,path)
            self.assertEqual({row['stage'] for row in r},{'refine'})
            self.assertEqual({row['source_run'] for row in r},{path.name,source.name})
            self.assertEqual(len(d['training']),len({row['instance_id'] for row in r}))
            with self.assertRaises(ValueError):fit(r[:-1],d,p,'10')
            self.assertEqual(len(fit(r,d,p,'10')['regions']),2)

    def test_regional_inputs_disjoint_and_within_local_integer_ranges(self):
        from milp_lab.joint_regions import regional_plan
        import math
        design=regional_plan(json.loads((ROOT/'teams/joint-regions.json').read_text(encoding='utf8')))
        keys=['training','validation','configuration_test','topology_test']
        def all_inputs(d):
            return {json.dumps(x['params'],sort_keys=True) for key in keys for x in d[key]}
        self.assertFalse(all_inputs(design)&all_inputs(plan()))
        self.assertEqual(len(all_inputs(design)),13)
        for name,speed in [('Mesh',100),('DGX1',25),('NDv2',12.5)]:
            regimes=set()
            for split in keys:
                for item in design[split]:
                    t=item['params']['TopologyParams']
                    if t['name']!=name:continue
                    dt=item['params']['InstanceParams']['epoch_duration']
                    cap=speed*dt*t['bandwidth_scale']/t['chunk_size']
                    alpha=t['latency_us']*1e-6/dt
                    regimes.add((int(cap),math.ceil(alpha) if alpha>.1 else 0))
            self.assertEqual(len(regimes),1)

    def test_unique_inputs_unseen_topology_and_full_factorial(self):
        for extended in (True,False):
            data=plan(extended)
            items=sum((data[k] for k in ('training','validation','configuration_test','topology_test')),[])
            self.assertEqual(len(items),len({json.dumps(i['params'],sort_keys=True) for i in items}))
            self.assertEqual({i['params']['TopologyParams']['name'] for i in data['topology_test']},{'DGX2'})
            self.assertNotIn('DGX2',{i['params']['TopologyParams']['name'] for i in data['training']})
        self.assertEqual(len(actions({'default':{},'a':{},'b':{}})),6)

    def test_parameter_domain_typed_and_protected(self):
        d=domains()['combine']
        for name,value in [('lp/threads',4),('limits/gap',.1),('randomization/lpseed',0),
                           ('presolving/maxrounds',False),('branching/scorefunc','x')]:
            self.assertFalse(permitted({name:value},d))
        self.assertTrue(permitted({'separating/maxroundsroot':0},d))

    def test_no_private_fields_in_aggregate(self):
        design,options,rows=fixture()
        self.assertEqual(set(feedback(rows)),{'tree_activity','proofs','dominant_cost'})
        self.assertEqual(feedback(rows)['proofs'],'all_proven_before_limit')
        self.assertNotIn('Mesh',str(feedback(rows)))

    def test_no_test_labels_or_duplicate_rows(self):
        d,p,r=fixture()
        for invalid in (r[:-1],r+[r[0]],[{**r[0],'stage':'topology_test'}]+r[1:]):
            with self.assertRaises(ValueError):fit(invalid,d,p,'10')

    def test_uses_joint_configuration_and_rejects_dormant_callbacks(self):
        d,p,r=fixture()
        selector=fit(r,d,p,'10')
        v=selector['examples'][0]['features']
        result=choose_profile(selector,v)
        self.assertEqual(result['profile'],'milp+lean')
        self.assertEqual(result['formulation'],'candidate')
        self.assertEqual(choose_profile(selector,{**v,'chunks':8})['profile'],'default')
        for row in r:
            if row['profile']=='ref+lean':row['pipeline_seconds']=1.1
        selector=fit(r,d,p,'10')
        self.assertEqual(choose_profile(selector,v)['formulation'],'reference')

    def test_proof_regression_is_censored_and_blocks_release(self):
        d,p,r=fixture()
        selector=fit(r,d,p,'10')
        sample=[dict(row,features=selector['examples'][0]['features']) for row in r if row['instance_id']==r[0]['instance_id']]
        for row in sample:
            if row['profile']=='milp+lean' and row['seed']==1:row['status']='timelimit'
        result=evaluate(sample,selector,True)
        self.assertIsNone(result['cases'][0]['total'])
        self.assertFalse(gate(result,d))

    def test_runtime_has_single_optimize_call_and_no_agent_dependencies(self):
        source=ast.parse((ROOT/'milp_lab/transfer_runtime.py').read_text(encoding='utf8'))
        self.assertEqual(len([n for n in ast.walk(source) if isinstance(n,ast.Call) and
                              isinstance(n.func,ast.Attribute) and n.func.attr=='optimize']),1)
        self.assertFalse(any(isinstance(n,ast.ImportFrom) and 'agent' in str(n.module) for n in ast.walk(source)))

    def test_replay_completed_run_when_available(self):
        for path in (ROOT/'runs/joint').glob('*/audit.json'):
            self.assertEqual(verify(path.parent),json.loads(path.read_text(encoding='utf8')))
