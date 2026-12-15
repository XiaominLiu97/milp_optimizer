"""Proof checker negative cases, original SCIP feasibility and optimum comparisons."""
from pathlib import Path
import unittest

from milp_lab.teccl_mesh_exact import _construct, _verify_routes, try_solve
from milp_lab.worker import build_model, verify_solution


MODEL = Path(__file__).resolve().parents[1] / "examples" / "teccl_allgather"


def params(c=1, h=4):
    return {"TopologyParams": {"name": "Mesh", "side_length": 2, "alpha": [0, 0],
                               "chunk_size": 0.0625, "chassis": 1},
            "InstanceParams": {"num_chunks": c, "num_epochs": h},
            "use_one_less_epoch": False}


class MeshCertificateTests(unittest.TestCase):
    def test_bounds_across_full_chunk_range_and_unseen_horizons(self):
        for c in range(1, 9):
            shortest = (3 * c + 1) // 2
            for h in (shortest, shortest + 1, shortest + 3):
                with self.subTest(chunks=c, epochs=h):
                    result = try_solve(params(c, h))
                    expected = -100 * sum(min(3*c, t*d) for t in range(1, h+1) for d in (2, 3, 3, 2))
                    self.assertEqual((result["objective"], result["dual_bound"]), (expected, expected))
                    self.assertEqual(result["n_vars"], 74*c*h)
                    self.assertEqual(len(result["solution"]), result["n_vars"])
                    self.assertEqual(result["solution"], result["mapped_solution"])
                    self.assertIsNot(result["solution"], result["mapped_solution"])
                    self.assertTrue(result["feasible"])

    def test_unsupported_inputs_fall_back(self):
        for section, key, value in [("TopologyParams", "name", "DGX1"), ("TopologyParams", "side_length", 3),
                                   ("TopologyParams", "alpha", [0.1, 0]), ("TopologyParams", "chassis", 2),
                                   ("TopologyParams", "chunk_size", float("nan")),
                                   ("InstanceParams", "num_chunks", True), ("InstanceParams", "num_chunks", 4),
                                   ("InstanceParams", "epoch_type", 3), ("InstanceParams", "epoch_multiplier", 2),
                                   ("InstanceParams", "objective_type", 1), ("InstanceParams", "epoch_duration", .5),
                                   ("InstanceParams", "symmetry", True)]:
            p = params()
            p[section][key] = value
            self.assertIsNone(try_solve(p))
        p = params()
        p["use_one_less_epoch"] = True
        self.assertIsNone(try_solve(p))

    def test_rejects_schedule_tampering(self):
        # A duplicate transmission consumes link capacity twice.
        sched = _construct(2, 5)
        sched[0].append(sched[0][0])
        with self.assertRaises(ValueError):
            _verify_routes(2, 5, sched)
        # A feasible but unnecessarily delayed schedule misses the reward bound.
        sched = [[]] + _construct(2, 4)
        with self.assertRaisesRegex(ValueError, "objective certificate"):
            _verify_routes(2, 5, sched)


try:
    from pyscipopt import Model
except ImportError:
    Model = None


@unittest.skipUnless(Model is not None, "requires working PySCIPOpt")
class OriginalModelTests(unittest.TestCase):
    def test_scip_validates_full_assignment_and_value(self):
        for c, h in ((1, 2), (1, 7), (2, 3), (3, 5), (4, 7), (8, 12)):
            with self.subTest(chunks=c, epochs=h):
                p = params(c, h)
                result = try_solve(p)
                ok, obj, errors = verify_solution(MODEL, p, result["mapped_solution"], result["objective"], "minimize")
                self.assertTrue(ok, errors)
                self.assertEqual(result["objective"], obj)

    def test_fresh_scip_optima_match(self):
        for c, h in ((1, 3), (2, 4)):
            p = params(c, h)
            result = try_solve(p)
            model = build_model(MODEL, p)
            try:
                self.assertEqual(model.getNConss(), result["n_cons"])
                model.setRealParam("limits/time", 10)
                model.optimize()
                self.assertEqual(str(model.getStatus()), "optimal")
                self.assertAlmostEqual(model.getObjVal(), result["objective"])
            finally:
                model.freeProb()
