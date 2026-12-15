import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.team import prepare_context, proposal_layers
from milp_lab.storage import apply_proposal
from milp_lab.orchestrator import validate_config

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('exact_team_builder', ROOT/'tools/build_exact_team.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

class ExactTeamTests(unittest.TestCase):
    def test_review_counterexample_is_repaired_within_same_budget(self):
        from milp_lab.mapping_repair import repair_with_agent
        with tempfile.TemporaryDirectory() as temp:
            candidate=Path(temp)/'candidate';candidate.mkdir()
            (candidate/'model.py').write_text('unchanged')
            (candidate/'mapping.py').write_text('initial')
            (candidate/'domain.json').write_text('{}')
            calls=[];reviews=[]
            valid=[dict(instance_id='train',seed=0,status='optimal',feasible=True)]
            def ask(context,label):
                calls.append(context)
                if len(calls)==2:
                    self.assertEqual(context['diagnostic']['independent_review']['summary'],'no-copy counterexample')
                return dict(approve=True,files=[dict(path='mapping.py',content=f'variant_{len(calls)}')])
            def review(path,label,rows,proposal):
                reviews.append(label)
                return dict(approve=len(reviews)==2,summary='no-copy counterexample')
            result=repair_with_agent(candidate,'attempt',{'measurements':valid},ask,lambda p,n:valid,valid,attempts=2,review=review)
            self.assertIsNotNone(result)
            self.assertEqual(len(reviews),2)
            self.assertEqual(result[0].name,'attempt.mapping-agent-repair-2')

    def test_mapping_syntax_error_is_fed_back_without_benchmarking(self):
        from milp_lab.mapping_repair import repair_with_agent
        with tempfile.TemporaryDirectory() as temp:
            candidate=Path(temp)/'candidate';candidate.mkdir()
            (candidate/'model.py').write_text('unchanged')
            (candidate/'mapping.py').write_text('initial')
            (candidate/'domain.json').write_text('{}')
            calls=[];benchmarks=[]
            valid=[dict(instance_id='train',seed=0,status='optimal',feasible=True)]
            def ask(context,label):
                calls.append(context)
                if len(calls)==2:
                    self.assertIn('SyntaxError',context['diagnostic']['training_failures'][0]['error'])
                    self.assertIsNotNone(context['diagnostic']['rejected_patch'])
                return dict(approve=True,files=[dict(path='mapping.py',content='def broken(' if len(calls)==1 else 'fixed')])
            def benchmark(path,label):benchmarks.append(label);return valid
            result=repair_with_agent(candidate,'attempt',{'measurements':[]},ask,benchmark,valid,attempts=2)
            self.assertIsNotNone(result)
            self.assertEqual(len(benchmarks),1)

    def test_mapping_exception_preserves_solved_vector(self):
        from milp_lab.runner import run_instance
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); reference=root/'reference';candidate=root/'candidate'
            reference.mkdir(); candidate.mkdir()
            source='from pyscipopt import Model\ndef build_model(p):\n m=Model();x=m.addVar(name="x",vtype="B");m.addCons(x>=1);m.setObjective(x);return m\n'
            for target in (reference,candidate):
                (target/'model.py').write_text(source)
                (target/'domain.json').write_text('{"type":"object"}')
            (candidate/'mapping.py').write_text('def map_solution(p,values):\n return missing_name\n')
            row=run_instance(candidate,reference,{},time_limit=5,gap_limit=0,seed=0)
            self.assertEqual(row['status'],'error')
            self.assertIn('NameError',row['error'])
            self.assertEqual(row['solution'],{'x':1.0})
            self.assertFalse(row['feasible'])

    def test_mapping_contract_separates_indices_without_disclosing_values(self):
        from milp_lab.mapping_repair import training_mapping_contract
        data=training_mapping_contract([dict(instance_id='train',solution={'buffer_0_8_0_5':0.123456,'flow_0_8_7_0_5':0.123456,'aux_var_0_8_0_5':0.123456})])
        self.assertEqual(data['rows'][0]['groups']['aux_var']['index_ranges'],[[0,0],[8,8],[0,0],[5,5]])
        self.assertNotIn('0.123456',str(data))

    def test_second_mapping_repair_uses_latest_error_and_source(self):
        from milp_lab.mapping_repair import repair_with_agent
        from milp_lab.storage import fingerprint
        with tempfile.TemporaryDirectory() as temp:
            candidate=Path(temp)/'candidate';candidate.mkdir()
            (candidate/'model.py').write_text('model unchanged')
            (candidate/'mapping.py').write_text('initial')
            (candidate/'domain.json').write_text('{}')
            original=fingerprint(candidate); calls=[]; trace=[]
            valid=[dict(instance_id='train',seed=0,status='optimal',feasible=True)]
            def ask(context,label):
                calls.append(context)
                if len(calls)==2:
                    self.assertEqual(context['diagnostic']['training_failures'][0]['error'],'NameError: v')
                    self.assertIn('broken_again',context['sources']['mapping.py'])
                content='broken_again' if len(calls)==1 else 'fixed'
                return dict(approve=True,files=[dict(path='mapping.py',content=content)])
            def benchmark(path,label):
                return [dict(instance_id='train',seed=0,status='error',feasible=False,error='NameError: v')] if len(calls)==1 else valid
            result=repair_with_agent(candidate,'attempt',{'measurements':[{'error':'extra variables'}]},ask,benchmark,valid,attempts=2,on_attempt=trace.append)
            self.assertIsNotNone(result)
            self.assertEqual(len(calls),2)
            self.assertEqual(len(trace),2)
            self.assertEqual(result[0].name,'attempt.mapping-agent-repair-2')
            self.assertEqual(fingerprint(candidate),original)

    def test_controller_repairs_mapping_once_before_downstream_and_holdout(self):
        from milp_lab.orchestrator import optimize, DEFAULTS
        from milp_lab.storage import write_json, read_json
        calls = []
        class Backend:
            def call(self,role,context,workdir):
                calls.append((role,context))
                files = []
                if role == 'formulation':
                    fixed = context.get('diagnostic',{}).get('phase') == 'mapping_only_repair'
                    files = [{'path':'mapping.py','content':f'# {"fixed" if fixed else "broken"}\ndef map_solution(p,v): return v'}]
                return dict(summary='fixture',files=files,assumptions=[],risks=[],approve=True)
        def measured(candidate,reference,params,**kwargs):
            changed = candidate != reference
            broken = changed and '# broken' in (candidate/'mapping.py').read_text()
            return dict(status='optimal',feasible=not broken,objective=10,objective_sense='minimize',gap=0,
                        verification_errors=['SCIP rejected mapped solution'] if broken else [],
                        solution={'x':1},mapped_solution={'x':1},wall_time=1 if changed else 4)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root/'input'
            project.mkdir()
            (project/'model.py').write_text('def build_model(p): return None')
            write_json(project/'domain.json',{'type':'object'})
            write_json(project/'instances.json',{s:[{'id':s,'params':{'split':s}}] for s in ('train','validation','test')})
            team = builder.build()
            next(n for n in team['nodes'] if n['role']=='tuning')['tuning_mode'] = 'parameters'
            with patch('milp_lab.runner.run_instance',side_effect=measured),patch('milp_lab.exporter.export_bundle'):
                run = optimize(project,{**DEFAULTS,'rounds':1,'seeds':[0],'mapping_repair_attempts':1},root/'runs',backend=Backend(),team=team)
            release = read_json(run/'release.json')
            self.assertEqual(release['selected'],'r1-milp_projection.mapping-agent-repair')
            self.assertEqual(sum(role=='formulation' for role,_ in calls),2)
            repaired_context = next(c for role,c in calls if role=='formulation' and c.get('diagnostic',{}).get('phase')=='mapping_only_repair')
            self.assertEqual([r['id'] for r in repaired_context['instances']],['train'])
            for role,ctx in calls:
                if role in ('tuning','heuristic'):
                    self.assertIn('# fixed',ctx['sources']['mapping.py'])

    def test_mapping_repair_preserves_model_and_revalidates_before_adoption(self):
        from milp_lab.mapping_repair import repair_with_agent
        from milp_lab.storage import fingerprint
        with tempfile.TemporaryDirectory() as temp:
            candidate = Path(temp)/'candidate'
            candidate.mkdir()
            (candidate/'model.py').write_text('model unchanged')
            (candidate/'mapping.py').write_text('broken mapping')
            (candidate/'domain.json').write_text('{}')
            before = fingerprint(candidate)
            valid = [{'instance_id':'one','seed':0,'status':'optimal','feasible':True}]
            seen = []
            def ask(context,label):
                self.assertIn('training_failures',context['diagnostic'])
                return {'approve':True,'files':[{'path':'mapping.py','content':'def map_solution(params, values): return dict(values)'}]}
            def benchmark(path,label):
                seen.append(label)
                self.assertEqual((path/'model.py').read_text(),'model unchanged')
                return valid
            result = repair_with_agent(candidate,'attempt',{'measurements':[{'verification_errors':['bad lift']}]},ask,benchmark,valid)
            self.assertIsNotNone(result)
            self.assertEqual(len(seen),1)
            self.assertEqual(fingerprint(candidate),before)
            with self.assertRaises(ValueError):
                repair_with_agent(candidate,'bad',{'measurements':[]},
                    lambda c,n:{'approve':True,'files':[{'path':'model.py','content':'replacement'}]},benchmark,valid)

    def test_executable_dependency_graph_and_methodology_delivery(self):
        team = builder.build()
        layers = [[n['id'] for n in layer] for layer in proposal_layers(team)]
        self.assertEqual(layers[0], ['milp_projection'])
        self.assertEqual(set(layers[1]), {'scip_parameters','scip_backend'})
        for node in team['nodes']:
            context = prepare_context(node, {'sources':{'model.py':'example'}, 'instances':[]})
            self.assertEqual(context['reference_material'], node['reference'])
            self.assertIn('完成条件', context['reference_material'])
        self.assertEqual(next(n for n in team['nodes'] if n['id']=='scip_backend')['base_from'], 'milp_projection')

    def test_backend_cannot_rewrite_model_or_evaluator(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)/'parent'
            parent.mkdir()
            (parent/'model.py').write_text('original')
            (parent/'domain.json').write_text('{}')
            for path in ('model.py','domain.json','../worker.py'):
                with self.assertRaises(ValueError):
                    apply_proposal(parent, Path(temp)/'candidate', 'heuristic',
                                   {'files':[{'path':path,'content':'replacement'}]})

if __name__ == '__main__':
    unittest.main()
