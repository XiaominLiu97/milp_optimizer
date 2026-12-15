import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from milp_lab.teccl_compact import build_candidate, map_compact_solution
from milp_lab.runner import run_instance, wait_for_worker

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/teccl_allgather"


class CompactTests(unittest.TestCase):
    def test_zero_outflow_aux_and_multisegment_names(self):
        vals = {"buffer_0_1_0_0": 0., "buffer_0_1_0_1": 1., "buffer_0_1_0_2": 1.,
                "total_demand_0_1_0_2": 1., "flow_0_1_2_0_1": 1.}
        mapped = map_compact_solution({"TopologyParams":{"name":"Mesh"}}, vals)
        self.assertEqual(mapped["aux_var_0_1_0_0"], 0.)
        self.assertEqual(mapped["aux_var_0_1_0_1"], 1.)
        self.assertEqual(mapped["total_demand_0_1_0_0"], 1.)
        self.assertEqual(mapped["total_demand_0_1_0_1"], 1.)
        self.assertEqual(map_compact_solution({"TopologyParams":{"name":"DGX1"}}, vals), vals)

    def test_real_scip_all_supported_objectives(self):
        from importlib.util import find_spec
        if not find_spec("pyscipopt"): self.skipTest("SCIP unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            cand = build_candidate(EXAMPLE, Path(tmp) / "candidate")
            for objective in (1,2,3):
                params = json.loads((EXAMPLE/"params.json").read_text())
                params["InstanceParams"]["objective_type"] = objective
                params["use_one_less_epoch"] = (objective == 2)
                before = run_instance(EXAMPLE, EXAMPLE, params, time_limit=10)
                after = run_instance(cand, EXAMPLE, params, time_limit=10)
                for row in (before, after):
                    self.assertEqual(row["status"], "optimal", row.get("error"))
                    self.assertTrue(row["feasible"], row["verification_errors"])
                self.assertAlmostEqual(before["objective"], after["objective"])
                self.assertLess(after["n_vars"], before["n_vars"])
                self.assertLess(after["n_cons"], before["n_cons"])
                self.assertIn("verify_seconds", after["phase_times"])

    def test_posix_wait_uses_blocking_reap(self):
        import os
        if os.name != "posix": self.skipTest("POSIX branch")
        child = Mock(returncode=0)
        self.assertEqual(wait_for_worker(child, 2), 0)
        child.wait.assert_called_once_with()
