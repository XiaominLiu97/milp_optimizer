import importlib.util
import json
from pathlib import Path
import unittest
from jsonschema import Draft202012Validator

from milp_lab.orchestrator import load_project
from milp_lab.worker import load_module

ROOT=Path(__file__).resolve().parents[1]
PROJECT=ROOT/"examples"/"teccl_allgather_ndv2"
BASE=ROOT/"examples"/"teccl_allgather"


class NDTreatments(unittest.TestCase):
    def test_source_license_and_domain(self):
        for name in ["model.py","mapping.py","settings.json","SOURCE_PROVENANCE.json","LICENSE.TECCL"]:
            self.assertEqual((PROJECT/name).read_bytes(),(BASE/name).read_bytes())
        valid=Draft202012Validator(json.loads((PROJECT/"domain.json").read_text())).is_valid
        p=json.loads((PROJECT/"params.json").read_text())
        self.assertTrue(valid(p))
        for name,chassis in (("NDv3",2),("NDv2",1),("Mesh",2),("DGX2",2)):
            tp={**p["TopologyParams"],"name":name,"chassis":chassis}
            self.assertFalse(valid({**p,"TopologyParams":tp}))

    def test_split_and_regression(self):
        cases=load_project(PROJECT)
        p=json.loads((PROJECT/"params.json").read_text())
        reg=json.loads((PROJECT/"regression_infeasible.json").read_text())
        self.assertEqual(reg["expected_status"],"infeasible")
        self.assertEqual(p,cases["train"][0]["params"])
        self.assertTrue(all(row["params"]!=reg["instance"]["params"] for rows in cases.values() for row in rows))

    @unittest.skipUnless(importlib.util.find_spec("pyscipopt"),"PySCIPOpt not installed")
    def test_effective_original_topology(self):
        p=json.loads((PROJECT/"params.json").read_text())
        effective=load_module(PROJECT/"model.py").describe(p)
        self.assertEqual(effective["nodes"],16)
        self.assertEqual(effective["switch_indices"],[0])
        self.assertEqual(effective["demand_endpoints"],list(range(1,16)))
        self.assertEqual(effective["nonlocal_demands"],210)
        self.assertAlmostEqual(effective["epoch_duration"],0.005)
