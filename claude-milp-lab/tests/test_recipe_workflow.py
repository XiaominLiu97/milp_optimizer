import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.recipe_workflow import decision, optimize_recipes
from milp_lab.storage import read_json

ROOT=Path(__file__).resolve().parents[1]

class RecipeWorkflowTests(unittest.TestCase):
    def test_main_entry_routes_declared_workflow(self):
        from milp_lab.orchestrator import optimize
        team=read_json(ROOT/'teams/exact-recipes.json')
        cfg=read_json(ROOT/'teams/exact-recipes.live.json')
        backend=object()
        with patch('milp_lab.recipe_workflow.optimize_recipes',return_value='routed') as route:
            self.assertEqual(optimize('project',cfg,'output',backend=backend,team=team),'routed')
            self.assertIs(route.call_args.kwargs['backend'],backend)

    def test_decision_rejects_code_instead_of_silently_compiling(self):
        with self.assertRaises(ValueError):decision({'approve':True,'files':[{'path':'model.py','content':'bad'}]})
        self.assertFalse(decision({'approve':False,'files':[]}))

    def test_scoped_context_independent_rejection_and_frozen_selection(self):
        calls=[]
        class Backend:
            def call(self,role,context,workdir):
                calls.append((workdir.parent.name,context))
                if role=='diagnostic' and workdir.name=='decision':
                    raise RuntimeError('Connection dropped (ECONNRESET)')
                # Reject one branch; other independent specialists must still run.
                return {'approve':workdir.parent.name!='fixed_min','summary':'scoped decision',
                        'files':[],'assumptions':[],'risks':[]}
        def run(candidate,reference,params,**kw):
            return {'status':'optimal','feasible':True,'objective':-10,'objective_sense':'minimize',
                    'solve_time':1,'wall_time':1,'process_wall_time':1 if candidate==reference else .4}
        config=read_json(ROOT/'teams/exact-recipes.live.json')
        team=read_json(ROOT/'teams/exact-recipes.json')
        with tempfile.TemporaryDirectory() as tmp,patch('milp_lab.recipe_workflow.run_instance',side_effect=run),patch('milp_lab.recipe_workflow.export_bundle'):
            path=optimize_recipes(ROOT/'examples/teccl_topology_split_v1',config,tmp,team,Backend())
            frozen=read_json(path/'frozen_candidate.json')
            self.assertEqual(frozen['recipes'],['max_projection','demand_and'])
            self.assertTrue(frozen['exact_training_passed'])
            events=[json.loads(line) for line in (path/'events.jsonl').read_text().splitlines()]
            holdout=next(i for i,e in enumerate(events) if e['kind']=='holdout')
            self.assertFalse(any(e['kind']=='agent_started' and e['node_id']!='reporter' for e in events[holdout:]))
        self.assertEqual(len(calls),9)
        for name,context in calls:
            if name=='reporter':continue
            text=json.dumps(context)
            self.assertNotIn('DGX1',text)
            self.assertNotIn('DGX2',text)
            if name in {'max_projection','fixed_min','demand_and'}:
                self.assertEqual(context['card']['id'],name)

if __name__=='__main__':unittest.main()
