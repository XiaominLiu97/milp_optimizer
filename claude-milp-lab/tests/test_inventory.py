import unittest,tempfile,shutil
from pathlib import Path
from milp_lab.operator_study import ROOT,SOURCE,accelerator,instance,seal_bundle,same_quality

class InventoryTests(unittest.TestCase):
    def test_inventory(self):
        prior=accelerator(SOURCE/'bundle')
        with tempfile.TemporaryDirectory() as d:
            b=Path(d)/'bundle'
            shutil.copytree(SOURCE/'bundle',b)
            for name in ['compact_inventory.py','operator_dsl.py','teccl_plugins.py','transfer_runtime.py']:
                shutil.copyfile(ROOT/'milp_lab'/name,b/('solve.py' if name=='transfer_runtime.py' else name))
            seal_bundle(b)
            engine=accelerator(b)
            for top,size,ch,h,bw,lat in [('Mesh',2,2,10,.81,180),('Mesh',2,4,7,.43,210),('DGX1',1,1,10,1.33,246),
                                            ('NDv2',1,2,10,1.38,71),('Mesh',3,2,11,1.31,184),('DGX2',2,1,6,1.22,295)]:
                p=instance('diff',top,size=size,chunks=ch,epochs=h,bandwidth=bw,latency=lat)['params']
                a,_=prior.solve(p,8,73,warm_start='off')
                z,_=engine.solve(p,8,73,warm_start='off',experiment=dict(formulation='inventory',profile='compact',settings=a['settings']))
                print(top,a['status'],z['status'],a['objective'],z['objective'],a['pipeline_seconds'],z['pipeline_seconds'],z['verification_errors'][:1],flush=True)
                self.assertTrue(same_quality(a,z))
                self.assertEqual(z['verification_errors'],[])
