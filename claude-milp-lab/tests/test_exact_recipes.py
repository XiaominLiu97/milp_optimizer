import copy
from pathlib import Path
import tempfile
import unittest

from milp_lab.exact_recipes import compile_candidate,compile_model,catalog,proof_evidence
from milp_lab.storage import read_json
from milp_lab.worker import build_model,load_module
from milp_lab.runner import run_instance

ROOT=Path(__file__).resolve().parents[1]
REFERENCE=ROOT/'examples/teccl_topology_split_v1'


def params(top='Mesh',chassis=1,objective=3,copy_switch=True,symmetry=False,early=False,horizon=5,chunks=1):
    return dict(TopologyParams=dict(name=top,chassis=chassis,side_length=2,chunk_size=.0625),
        InstanceParams=dict(collective=1,solution_method=1,num_epochs=horizon,num_chunks=chunks,
            epoch_type=2,objective_type=objective,switch_copy=copy_switch,symmetry=symmetry,
            switch_to_gpu_link_on=False),use_one_less_epoch=early)


class ExactRecipeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.candidate=compile_candidate(REFERENCE,Path(self.temp.name)/'candidate',
                                         ['max_projection','fixed_min','demand_and'])

    def test_unknown_recipe_and_changed_source_fail_closed(self):
        source=(REFERENCE/'model.py').read_text()
        for src,recipes in ((source+'\n# changed',[]),(source,['guess']),(source,['fixed_min','fixed_min'])):
            with self.assertRaises(ValueError):compile_model(src,recipes)
        self.assertEqual(compile_model(source,[]),source)

    def test_proof_evidence_rejects_changed_symmetric_equality(self):
        rule=next(r for r in catalog()['rules'] if r['id']=='max_projection')
        evidence=proof_evidence(rule)
        self.assertTrue(evidence['symmetric_equality_AST_unchanged'])
        rule['after_method']=rule['after_method'].replace('switch_node_constr == self.aux_var','switch_node_constr >= self.aux_var')
        with self.assertRaisesRegex(ValueError,'Symmetric equality'):proof_evidence(rule)

    def test_original_names_across_topologies_and_branches(self):
        cases=[params('NDv2',c,copy_switch=b,horizon=2) for c in range(1,5) for b in (False,True)]
        cases += [params('DGX2',2,copy_switch=b,symmetry=s,horizon=2) for b in (False,True) for s in (False,True)]
        cases += [params(objective=o,early=e,chunks=2,horizon=3) for o in (1,2,3) for e in (False,True)]
        cases += [params('DGX1',objective=2,horizon=2)]
        mapper=load_module(self.candidate/'mapping.py')
        for inp in cases:
            with self.subTest(params=inp):
                original=build_model(REFERENCE,inp);candidate=build_model(self.candidate,inp)
                try:
                    names={v.name for v in original.getVars(transformed=False)}
                    values={v.name:0.0 for v in candidate.getVars(transformed=False)}
                    mapped=mapper.map_solution(inp,values)
                    self.assertFalse(names-set(mapped),sorted(names-set(mapped))[:10])
                    self.assertFalse(set(mapped)-names,sorted(set(mapped)-names)[:10])
                finally:original.freeProb();candidate.freeProb()

    def test_solved_vectors_lift_and_objectives_match(self):
        cases=[params(objective=o,early=e) for o in (1,2,3) for e in (False,True)]
        cases += [params('NDv2',1,copy_switch=False,horizon=8),params('DGX1',objective=2,horizon=5)]
        for inp in cases:
            with self.subTest(params=inp):
                before=run_instance(REFERENCE,REFERENCE,inp,time_limit=10,gap_limit=0,seed=0)
                after=run_instance(self.candidate,REFERENCE,inp,time_limit=10,gap_limit=0,seed=0)
                self.assertNotIn('error',after,after.get('error'))
                self.assertFalse(after['verification_errors'],after['verification_errors'])
                self.assertEqual(before['status'],after['status'])
                if before['status']=='optimal':
                    self.assertTrue(after['feasible'])
                    self.assertAlmostEqual(before['objective'],after['objective'],places=6)
                else:self.assertEqual(before['status'],'infeasible')


if __name__=='__main__':unittest.main()
