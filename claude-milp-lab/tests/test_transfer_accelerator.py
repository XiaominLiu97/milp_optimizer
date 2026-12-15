import copy
import json
from pathlib import Path
import tempfile
import unittest
from milp_lab.transfer_artifact import build_bundle,seal_bundle
from milp_lab.storage import write_json
from milp_lab.worker import load_module

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'runs/exact-team/20261210T090503Z-58eb35c1'

def params(name='Mesh'):
    return {'TopologyParams':{'name':name,'side_length':2,'chassis':2 if name in ('NDv2','DGX2') else 1,'chunk_size':.0625},
            'InstanceParams':{'num_chunks':1,'num_epochs':8,'objective_type':3,'solution_method':1,'epoch_duration':.0025,'epoch_type':3}}

class TransferTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=build_bundle(SOURCE,Path(self.temp.name)/'accelerator')
        self.runtime=load_module(self.root/'solve.py')

    def test_expanded_tuning_inputs_all_fit_actual_adapter_schema(self):
        from jsonschema import validate
        from milp_lab.backend_tuning import make_plan
        schema=json.loads((self.root/'reference/domain.json').read_text())
        plan=make_plan()
        for split in ('training','validation','topology_test','configuration_test'):
            for item in plan[split]:
                with self.subTest(instance=item['id']):validate(item['params'],schema)

    def test_adaptive_dataset_schema_and_runtime_dispatch(self):
        from jsonschema import validate
        from tools.benchmark_adaptive_backend import plan
        from tests.test_scip_selector import fixture
        schema=json.loads((self.root/'reference/domain.json').read_text())
        data=plan()
        for split in ('calibration','validation','topology_test','configuration_test'):
            for item in data[split]:validate(item['params'],schema)
        selector,vector=fixture()
        write_json(self.root/'policy.json',{'settings':{},'selector':selector})
        seal_bundle(self.root);accelerator=self.runtime.Accelerator(self.root)
        self.assertEqual(accelerator.choose_settings(vector)[0],{'presolving/maxrounds':5})
        selector['solver_version']='0.0.0'
        write_json(self.root/'policy.json',{'settings':{},'selector':selector})
        seal_bundle(self.root);accelerator=self.runtime.Accelerator(self.root)
        self.assertEqual(accelerator.choose_settings(vector),({},'solver_version_mismatch'))

    def test_overrides_change_real_physics_for_all_four_families(self):
        module=load_module(self.root/'candidate/model.py')
        for top in ('Mesh','DGX1','NDv2','DGX2'):
            with self.subTest(topology=top):
                original=params(top);changed=copy.deepcopy(original)
                changed['TopologyParams'].update(bandwidth_scale=.75,latency_us=1200)
                a=module.describe(original);b=module.describe(changed)
                for i,row in enumerate(a['capacity']):
                    for j,c in enumerate(row):
                        if c>0:
                            self.assertAlmostEqual(b['capacity'][i][j],c*.75)
                            self.assertAlmostEqual(b['alpha'][i][j],.0012)
                self.assertNotEqual(a,b)

    def test_valid_start_reused_on_new_bandwidth_and_invalid_start_falls_back(self):
        accelerator=self.runtime.Accelerator(self.root)
        source=params();source['TopologyParams']['latency_us']=10
        first,entry=accelerator.solve(source,10,0,remember=True)
        self.assertEqual(first['status'],'optimal');self.assertIsNotNone(entry)
        changed=copy.deepcopy(source);changed['TopologyParams']['bandwidth_scale']=2
        auto,_=accelerator.solve(changed,10,0)
        self.assertFalse(auto['warm_start']['accepted'])
        actual,_=accelerator.solve(changed,10,0,warm_start='always')
        cold,_=accelerator.solve(changed,10,0,mode='original')
        self.assertTrue(actual['warm_start']['accepted'])
        self.assertEqual(actual['objective'],cold['objective']);self.assertTrue(actual['feasible'])
        self.assertNotEqual(first['effective_topology_sha256'],actual['effective_topology_sha256'])
        # Same variable names, but a genuinely invalid schedule must not enter SCIP.
        accelerator.bank[0]['values']={k:0 for k in accelerator.bank[0]['values']}
        rejected,_=accelerator.solve(changed,10,0,warm_start='always')
        self.assertFalse(rejected['warm_start']['accepted'])
        self.assertEqual(rejected['status'],'optimal');self.assertTrue(rejected['feasible'])
        accelerator.bank[0]['values'][next(iter(accelerator.bank[0]['values']))]=float('nan')
        rejected,_=accelerator.solve(changed,10,0,warm_start='always')
        self.assertFalse(rejected['warm_start']['accepted']);self.assertTrue(rejected['feasible'])

    def test_frozen_bundle_and_new_topology_fallback(self):
        accelerator=self.runtime.Accelerator(self.root)
        first,_=accelerator.solve(params(),10,0,remember=True)
        changed=params();changed['TopologyParams']['side_length']=3
        result,_=accelerator.solve(changed,10,0)
        self.assertFalse(result['warm_start']['accepted']);self.assertTrue(result['feasible'])
        self.assertNotEqual(first['features']['nodes'],result['features']['nodes'])
        with (self.root/'candidate/model.py').open('a') as f:f.write('\n# changed')
        with self.assertRaisesRegex(ValueError,'checksum'):self.runtime.Accelerator(self.root)

    def test_profile_ood_and_offline_bank_separation(self):
        write_json(self.root/'policy.json',{'settings':{'heuristics/rins/freq':5},'feature_envelope':{'nodes':[4,4]}})
        seal_bundle(self.root)
        accelerator=self.runtime.Accelerator(self.root)
        self.assertEqual(accelerator.choose_settings({'nodes':9}),({},'outside_offline_feature_range'))
        self.assertEqual(accelerator.choose_settings({'nodes':4})[0],{'heuristics/rins/freq':5})
        before=(self.root/'schedule-bank.json').read_bytes()
        accelerator.solve(params(),10,0,remember=True)
        self.assertEqual(before,(self.root/'schedule-bank.json').read_bytes())

    def test_validated_global_profile_is_applied_on_new_topology(self):
        settings={'separating/maxroundsroot':0,'presolving/maxrounds':5}
        write_json(self.root/'policy.json',{'settings':settings,'applicability':'validated_global',
                                         'feature_envelope':{'nodes':[4,4]}})
        seal_bundle(self.root)
        accelerator=self.runtime.Accelerator(self.root)
        self.assertEqual(accelerator.choose_settings({'nodes':32}),
                         (settings,'global_profile_passed_topology_validation'))
        inp=params('DGX1')
        tuned,_=accelerator.solve(inp,10,0,warm_start='off')
        cold,_=accelerator.solve(inp,10,0,mode='optimized_cold',warm_start='off')
        self.assertEqual(tuned['settings'],settings)
        self.assertEqual(tuned['status'],'optimal');self.assertEqual(cold['status'],'optimal')
        self.assertTrue(tuned['feasible']);self.assertEqual(tuned['objective'],cold['objective'])

    def test_new_latency_preserves_all_supported_objectives(self):
        accelerator=self.runtime.Accelerator(self.root)
        for objective in (1,2,3):
            with self.subTest(objective=objective):
                inp=params();inp['TopologyParams'].update(latency_us=500,bandwidth_scale=1.1)
                inp['InstanceParams'].update(objective_type=objective,num_chunks=2)
                before,_=accelerator.solve(inp,10,0,mode='original')
                after,_=accelerator.solve(inp,10,0)
                self.assertEqual(before['status'],after['status'])
                self.assertEqual(after['status'],'optimal')
                self.assertTrue(after['feasible']);self.assertAlmostEqual(before['objective'],after['objective'])

if __name__=='__main__':unittest.main()
