import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from milp_lab.full_pipeline import Progress,publication_decision,publish
from milp_lab.recipe_workflow import optimize_recipes
from milp_lab.storage import read_json,write_json

ROOT=Path(__file__).resolve().parents[1]

class FullPipelineTests(unittest.TestCase):
    def test_training_phase_never_solves_holdouts_even_on_fallback(self):
        for approve in (True,False):
            calls=[];families=[]
            class Backend:
                def call(self,role,context,workdir):
                    calls.append(role)
                    return {'approve':approve,'summary':'test','files':[],'assumptions':[],'risks':[]}
            def solve(candidate,reference,params,**kwargs):
                families.append(params['TopologyParams']['name'])
                return dict(status='optimal',feasible=True,objective=-10,objective_sense='minimize',solve_time=1,wall_time=1,process_wall_time=1)
            with tempfile.TemporaryDirectory() as tmp,patch('milp_lab.recipe_workflow.run_instance',side_effect=solve):
                run=optimize_recipes(ROOT/'examples/teccl_full_pipeline_v1',read_json(ROOT/'teams/exact-recipes.live.json'),tmp,
                    read_json(ROOT/'teams/full-pipeline.json'),Backend(),training_only=True)
                frozen=read_json(run/'frozen_candidate.json')
                self.assertTrue(frozen['exact_training_passed'])
                self.assertEqual(frozen['formulation_accepted'],approve)
                self.assertEqual(set(families),{'Mesh','DGX1'})
                self.assertNotIn('reporter',calls)
                self.assertFalse(list((run/'measurements').glob('*-test.json')))

    def test_rejected_publication_preserves_active(self):
        summary={'certified':False,'comparisons':{'configuration_test':{'quality_mismatches':[],
            'proof_regressions':[],'selected_cases':[],'cases':[]}}}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);run=root/'runs/new';run.mkdir(parents=True)
            active=root/'teams/adaptive-active.json';write_json(active,{'bundle':'old','certified':True})
            before=active.read_bytes()
            with patch('milp_lab.full_pipeline.ROOT',root):result=publish(run,summary,{'passed':True})
            self.assertEqual(result['status'],'retained_previous');self.assertEqual(active.read_bytes(),before)

    def test_proof_regression_blocks_publication(self):
        comparison={'quality_mismatches':[],'proof_regressions':['x'],'selected_cases':['x'],
            'cases':[{'id':'x','all_pairs_proven_equal':True,'speedup':2}]}
        self.assertFalse(publication_decision({'certified':True,'comparisons':{'configuration_test':comparison}},{'passed':True})['approved'])

    def test_completed_stage_timestamp_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Progress(Path(tmp));p.stage('milp','completed');first=p.value['stages'][0]['finished_at']
            p.stage('milp','completed');self.assertEqual(first,p.value['stages'][0]['finished_at'])

if __name__=='__main__':unittest.main()
