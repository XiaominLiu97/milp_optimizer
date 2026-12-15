import copy
import json
from pathlib import Path
import unittest
from milp_lab.scip_selector import fit_selector,choose_profile,CATEGORICAL,NUMERIC


def fixture():
    features={k:1. for k in CATEGORICAL+NUMERIC}
    features.update(nodes=8,switches=0,chunks=1,objective=3)
    examples=[{'id':str(i),'features':{**features,'epochs':i},'evidence':{
        'default':{'valid':True,'minimum_seed_speedup':1.,'median_speedup':1.},
        'fast':{'valid':True,'minimum_seed_speedup':1.2,'median_speedup':1.4}}} for i in (10,12)]
    return {'version':1,'enabled':True,'examples':examples,'profiles':{'default':{},'fast':{'presolving/maxrounds':5}},
        'neighbors':2,'max_distance':.6,'minimum_seed_speedup':1.02,'minimum_neighbor_geomean':1.15,'minimum_neighbor_speedup':1.05,
        'bounds':{k:[min(e['features'][k] for e in examples),max(e['features'][k] for e in examples)] for k in NUMERIC},
        'scales':{k:2. for k in NUMERIC}}, {**features,'epochs':11}


class SelectorTests(unittest.TestCase):
    def test_local_choice_and_outside_structure_semantics_fallback(self):
        selector,vector=fixture()
        self.assertEqual(choose_profile(selector,vector)['profile'],'fast')
        for changes in ({'switches':2},{'objective':1},{'epochs':15},{'nodes':32},{'alpha_threshold':.5},{'epochs':float('nan')}):
            self.assertEqual(choose_profile(selector,{**vector,**changes})['settings'],{})
        selector['enabled']=False
        self.assertEqual(choose_profile(selector,vector)['settings'],{})

    def test_single_neighbor_or_inconsistent_benefit_not_enough(self):
        selector,vector=fixture();selector['examples'][0]['evidence']['fast']['minimum_seed_speedup']=.6
        self.assertEqual(choose_profile(selector,vector)['settings'],{})
        selector,vector=fixture();selector['examples']=selector['examples'][:1]
        self.assertEqual(choose_profile(selector,vector)['settings'],{})

    def test_missing_features_and_nonlocal_bounds_fallback(self):
        selector,vector=fixture();del vector['links']
        self.assertEqual(choose_profile(selector,vector)['settings'],{})
        selector,vector=fixture();selector['bounds']['epochs']=[0,20]
        self.assertEqual(choose_profile(selector,{**vector,'epochs':13})['reason'],'outside_local_feature_range')

    def test_fit_cannot_consume_validation_labels(self):
        with self.assertRaises(ValueError):fit_selector([{'stage':'validation'}],[],{})

    def test_real_training_only_source_reproducible(self):
        root=Path(__file__).resolve().parents[1]/'runs/backend-tuning/expanded-v1'
        rows=[json.loads(l) for l in (root/'measurements.jsonl').read_text().splitlines()]
        train=[r for r in rows if r['stage']=='refine']
        profiles={n:v for n,v in json.loads((root/'search-space.json').read_text()).items() if n in {r['profile'] for r in train}}
        instances=json.loads((root/'plan.json').read_text())['training']
        a=fit_selector(train,instances,profiles)
        self.assertEqual(a,fit_selector(list(reversed(train)),instances,profiles))
        self.assertEqual(len(a['examples']),16)
        with self.assertRaises(ValueError):fit_selector(train+[next(r for r in rows if r['stage']=='validation')],instances,profiles)


if __name__=='__main__':unittest.main()
