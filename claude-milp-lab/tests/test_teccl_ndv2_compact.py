import json
import shutil
import tempfile
import unittest
from pathlib import Path
from importlib.util import find_spec

from milp_lab.teccl_ndv2_compact import build_candidate, map_ndv2_solution

BASE = Path(__file__).resolve().parents[1] / "examples/teccl_allgather"


class CandidateTests(unittest.TestCase):
    def test_switch_is_not_mapped_as_a_gpu(self):
        p = {"TopologyParams":{"name":"NDv2","chassis":2}}
        values = {"buffer_1_0_0_0":0, "buffer_1_2_0_0":0, "buffer_1_2_0_1":1,
                  "buffer_1_2_0_2":1,"flow_1_2_4_0_1":1,"flow_1_0_9_0_0":1,"total_demand_1_2_0_2":1}
        no_copy = map_ndv2_solution(p,values)
        self.assertNotIn("aux_var_1_0_0_0",no_copy)
        self.assertEqual(no_copy["aux_var_1_2_0_0"],0)
        self.assertEqual(no_copy["aux_var_1_2_0_1"],1)
        self.assertEqual(no_copy["total_demand_1_2_0_0"],1)
        copy = map_ndv2_solution(p,dict(values,aux_var_1_0_0_0=1))
        self.assertEqual(copy["aux_var_1_0_0_0"],1)
        self.assertEqual(map_ndv2_solution({"TopologyParams":{"name":"NDv2","chassis":4}},values),values)

    def test_domain_preserved_and_unknown_reference_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)/"base"
            base.mkdir()
            for f in ("model.py","mapping.py","settings.json","domain.json"):
                shutil.copy(BASE/f,base/f)
            (base/"domain.json").write_text('{"properties":{"name":{"const":"NDv2"}}}')
            cand = build_candidate(base,Path(tmp)/"candidate")
            self.assertEqual((cand/"domain.json").read_text(),(base/"domain.json").read_text())
            compile((cand/"model.py").read_text(),"candidate","exec")
            (base/"model.py").write_text((base/"model.py").read_text()+"\n# changed\n")
            with self.assertRaisesRegex(ValueError,"Unrecognized"):
                build_candidate(base,Path(tmp)/"unexpected")

    @unittest.skipUnless(find_spec("pyscipopt"),"Requires PySCIPOpt")
    def test_real_scip_bridge_rows_use_direction_and_original_switch_latency(self):
        from milp_lab.worker import build_model
        p = json.loads((BASE/"params.ndv2.json").read_text())
        p["InstanceParams"]["num_epochs"] = 3
        with tempfile.TemporaryDirectory() as tmp:
            cand = build_candidate(BASE,Path(tmp)/"candidate")
            for copy,latency in ((True,False),(False,True)):
                with self.subTest(copy=copy,latency=latency):
                    p["InstanceParams"].update(switch_copy=copy,switch_to_gpu_link_on=latency)
                    m = build_model(cand,p)
                    try:
                        vars = {v.name for v in m.getVars(transformed=False)}
                        rows = {r.name:r for r in m.getConss()}
                        self.assertIn("buffer_1_0_0_1",vars)
                        self.assertNotIn("aux_var_1_2_0_1",vars)
                        self.assertEqual("aux_var_1_0_0_1" in vars,copy)
                        self.assertNotIn("total_demand_1_2_0_1",vars)
                        self.assertIn("total_demand_1_2_0_2",vars)
                        row = m.getValsLinear(rows["ndv2_bridge_1_9_0_0"])
                        self.assertEqual(row["buffer_1_9_0_1"],1)
                        self.assertEqual(row["flow_1_0_9_0_0"],-1)
                        self.assertEqual("flow_1_0_9_0_1" in row,not latency)
                        # Reverse crossing uses the other original directed arc.
                        row = m.getValsLinear(rows["ndv2_bridge_9_1_0_0"])
                        self.assertEqual(row["flow_9_8_1_0_0"],-1)
                    finally:
                        m.freeProb()
