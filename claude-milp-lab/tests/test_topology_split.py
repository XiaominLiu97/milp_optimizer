import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.dataset_split import instance_digest,topology_groups,validate_protocol,training_feedback
from milp_lab.orchestrator import load_project,optimize,DEFAULTS
from milp_lab.storage import read_json,write_json,copy_candidate
from tools.create_topology_split import make_instances
from tools.build_topology_team import build_team

ROOT=Path(__file__).resolve().parents[1]
PROJECT=ROOT/'examples/teccl_topology_split_v1'

class TopologySplitTests(unittest.TestCase):
    def test_review_feedback_repairs_before_solver_tracks(self):
        calls=[]
        class Backend:
            def call(self,role,context,workdir):
                calls.append((role,context))
                files=[];approve=True
                if role=='formulation':
                    repair=context.get('diagnostic',{}).get('phase')=='mapping_only_repair'
                    if repair:
                        self_review=context['diagnostic']['independent_review']
                        assert self_review['approve'] is False
                    files=[dict(path='mapping.py',content='# fixed' if repair else '# incomplete')]
                if role=='verifier':
                    approve='# fixed' in context['candidate_sources']['mapping.py']
                return dict(summary='source-only mapping counterexample',files=files,assumptions=[],risks=[],approve=approve)
        def measured(candidate,reference,params,**kwargs):
            return dict(status='optimal',feasible=True,objective=10,objective_sense='minimize',gap=0,
                        verification_errors=[],solution={'x':1},wall_time=1 if candidate!=reference else 4)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);team=build_team()
            next(n for n in team['nodes'] if n['role']=='tuning')['tuning_mode']='parameters'
            with patch('milp_lab.runner.run_instance',side_effect=measured),patch('milp_lab.exporter.export_bundle'):
                run=optimize(self.project(root),{**DEFAULTS,'rounds':1,'seeds':[0],'mapping_repair_attempts':3},root/'runs',backend=Backend(),team=team)
            self.assertEqual(read_json(run/'release.json')['selected'],'r1-milp_projection.mapping-agent-repair')
        self.assertEqual(sum(role=='verifier' for role,_ in calls),2)
        for role,context in calls:
            if role in ('tuning','heuristic'):
                self.assertIn('# fixed',context['sources']['mapping.py'])
                self.assertNotIn('upstream_fallback',context)

    def test_review_rejection_prevents_downstream_inheritance(self):
        calls=[]
        class Backend:
            def call(self,role,context,workdir):
                calls.append((role,context))
                files=[dict(path='model.py',content=context['sources']['model.py']+'\n# unsafe fixture\n')] if role=='formulation' else []
                return dict(summary='fixture',files=files,assumptions=[],risks=[],approve=role!='verifier')
        def measured(candidate,reference,params,**kwargs):
            return dict(status='optimal',feasible=True,objective=10,objective_sense='minimize',gap=0,
                        verification_errors=[],solution={'x':1},wall_time=1)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);team=build_team()
            next(n for n in team['nodes'] if n['role']=='tuning')['tuning_mode']='parameters'
            with patch('milp_lab.runner.run_instance',side_effect=measured),patch('milp_lab.exporter.export_bundle'):
                optimize(self.project(root),{**DEFAULTS,'rounds':1,'seeds':[0]},root/'runs',backend=Backend(),team=team)
        roles=[r for r,_ in calls]
        self.assertLess(roles.index('verifier'),roles.index('tuning'))
        self.assertEqual(roles.count('verifier'),1)
        for role,context in calls:
            if role in ('tuning','heuristic'):
                self.assertNotIn('# unsafe fixture',context['sources']['model.py'])
                self.assertEqual(context['upstream_fallback']['selected_base'],'baseline')

    def test_failed_formulation_does_not_cancel_solver_tracks(self):
        calls=[]
        class Backend:
            def call(self,role,context,workdir):
                calls.append((role,context))
                return dict(summary='fixture', files=[], assumptions=[], risks=[], approve=role!='formulation')
        def measured(candidate,reference,params,**kwargs):
            return dict(status='optimal',feasible=True,objective=10,objective_sense='minimize',gap=0,
                        verification_errors=[],solution={'x':1},wall_time=1)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); team=build_team()
            next(n for n in team['nodes'] if n['role']=='tuning')['tuning_mode']='parameters'
            with patch('milp_lab.runner.run_instance',side_effect=measured),patch('milp_lab.exporter.export_bundle'):
                run=optimize(self.project(root),{**DEFAULTS,'rounds':1,'seeds':[0]},root/'runs',backend=Backend(),team=team)
            self.assertIn('tuning',[role for role,_ in calls])
            self.assertIn('heuristic',[role for role,_ in calls])
            self.assertFalse(any(h['status']=='dependency_skipped' for h in read_json(run/'history.json')))
            for role,context in calls:
                if role in ('tuning','heuristic'):
                    self.assertEqual(context['sources']['model.py'],(PROJECT/'model.py').read_text(encoding='utf-8'))

    def project(self,root):
        target=root/'input'
        copy_candidate(PROJECT,target)
        for name in ('instances.json','split_protocol.json'):
            write_json(target/name,read_json(PROJECT/name))
        return target

    def test_frozen_dataset_matches_three_disjoint_families(self):
        instances=load_project(PROJECT)
        self.assertEqual(instances,make_instances())
        self.assertEqual(topology_groups(instances),dict(train=['Mesh'],validation=['DGX1'],test=['DGX2']))
        self.assertTrue(all(len(rows)==3 for rows in instances.values()))
        self.assertFalse((PROJECT/'seed_candidate').exists())

    def test_same_family_with_different_horizon_or_chassis_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            project=self.project(Path(temp));instances=read_json(project/'instances.json')
            instances['test'][0]['params']['TopologyParams']['name']='DGX1'
            # Even declaring a new fingerprint cannot bypass the grouping guard.
            protocol=read_json(project/'split_protocol.json')
            protocol.update(groups=topology_groups(instances),instances_sha256=instance_digest(instances))
            write_json(project/'split_protocol.json',protocol)
            with self.assertRaisesRegex(ValueError,'Topology leakage'):
                validate_protocol(project,instances)

    def test_changed_data_and_historical_seed_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            project=self.project(Path(temp));instances=read_json(project/'instances.json')
            changed=copy.deepcopy(instances)
            changed['train'][0]['params']['InstanceParams']['num_epochs']+=1
            with self.assertRaisesRegex(ValueError,'Frozen dataset changed'):
                validate_protocol(project,changed)
            (project/'seed_candidate').mkdir()
            with self.assertRaisesRegex(ValueError,'without a historical'):
                validate_protocol(project,instances)

    def test_feedback_filter_preserves_training_and_does_not_mutate_evidence(self):
        context={'history':[{'train':{'speedup':2},'validation':{'reasons':['heldout-id']}}],
                 'loop_state':{'round_id':2,'champion_validation_speedup':5}}
        filtered=training_feedback(context)
        self.assertNotIn('validation',filtered['history'][0])
        self.assertEqual(filtered['history'][0]['train']['speedup'],2)
        self.assertNotIn('champion_validation_speedup',filtered['loop_state'])
        self.assertIn('validation',context['history'][0])

    def test_clean_team_has_no_historical_topology_measurements(self):
        for node in build_team()['nodes']:
            text=node['reference']+node['prompt']
            for marker in ('NDv2','DGX2','-36600','-177600','9.19'):
                self.assertNotIn(marker,text)

    def test_two_round_controller_keeps_holdouts_out_of_proposals_and_freezes_protocol(self):
        calls=[];timeline=[]
        class Backend:
            def call(self,role,context,workdir):
                calls.append((role,copy.deepcopy(context)));timeline.append(('agent',role))
                files=[]
                if role=='formulation':
                    files=[dict(path='model.py',content=context['sources']['model.py']+'\n# fixture iteration\n')]
                return dict(summary='fixture only',files=files,assumptions=[],risks=[],approve=True)
        def measured(candidate,reference,params,**kwargs):
            family=params['TopologyParams']['name'];timeline.append(('solve',family))
            return dict(status='optimal',feasible=True,objective=10,objective_sense='minimize',gap=0,
                verification_errors=[],solution={'x':1},wall_time=1 if candidate!=reference else 4)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);project=self.project(root);team=build_team()
            next(n for n in team['nodes'] if n['role']=='tuning')['tuning_mode']='parameters'
            with patch('milp_lab.runner.run_instance',side_effect=measured),patch('milp_lab.exporter.export_bundle'):
                run=optimize(project,{**DEFAULTS,'rounds':2,'seeds':[0]},root/'runs',backend=Backend(),team=team)
            self.assertEqual(read_json(run/'split_protocol.json'),read_json(project/'split_protocol.json'))
            self.assertEqual(read_json(run/'release.json')['dataset_split']['groups']['test'],['DGX2'])
        for role,context in calls:
            if role=='reporter':continue
            self.assertEqual({r['params']['TopologyParams']['name'] for r in context['instances']},{'Mesh'})
            for row in context.get('measurements',[]):self.assertTrue(row['instance_id'].startswith('train-'))
            for row in context.get('history',[]):self.assertNotIn('validation',row)
            self.assertNotIn('champion_validation_speedup',context.get('loop_state',{}))
        first_test=timeline.index(('solve','DGX2'))
        self.assertTrue(all(kind!='agent' or value=='reporter' for kind,value in timeline[first_test:]))
        self.assertEqual(sum(role=='formulation' for role,_ in calls),2)

if __name__=='__main__':unittest.main()
