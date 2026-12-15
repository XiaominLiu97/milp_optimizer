import importlib.util
import unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location("ndv2_card",Path(__file__).resolve().parents[1]/"tools/publish_ndv2_card.py")
card=importlib.util.module_from_spec(spec);spec.loader.exec_module(card)

def pair():
    row=dict(status="optimal",objective=-20,original_objective=-20,feasible=True,
             verification_errors=[],mapped_variables=50,process_wall_time=2.,
             gap=0.,instance_id="ndv2-fixture",seed=0,solution={"do_not_publish":54})
    return dict(instance="ndv2-fixture",seed=0,split="test",gap_target=0,scip_limit=30,
                reference=dict(row,process_wall_time=12),candidate=row,
                observed_same_quality_speedup=99999,time_to_proof_ratio_lower_bound=99999)

class CardTests(unittest.TestCase):
    def test_ratio_uses_only_comparable_verified_wall_times(self):
        p=pair()
        out=card.summary_row(p,"test")
        self.assertEqual(out["same_quality_speedup"],6)
        self.assertNotIn("solution",out)
        self.assertNotIn("do_not_publish",str(out))
        p["reference"].update(status="timelimit",gap=.25)
        self.assertIsNone(card.summary_row(p,"test")["same_quality_speedup"])
    def test_bad_or_unpaired_measurement_rejected(self):
        for side,field,value in [("candidate","mapped_variables",0),("candidate","status","timelimit"),
            ("reference","instance_id","mismatch"),("reference","objective",1),("candidate","verification_errors",["bad"])]:
            p=pair();p[side][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                card.summary_row(p,"test")

