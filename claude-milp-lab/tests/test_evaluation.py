import unittest
from milp_lab.evaluation import compare


def row(**changes):
    result = dict(instance_id="x", seed=0, status="optimal", objective=10.0,
                  objective_sense="minimize", feasible=True, verification_errors=[], wall_time=2.0, gap=0.0)
    result.update(changes)
    return result


class GateTests(unittest.TestCase):
    config = {"time_limit": 10, "gap_limit": 0, "max_slowdown": 2, "min_speedup": 1.05}

    def test_fast_wrong_solution_never_promotes(self):
        gate = compare([row()], [row(objective=9, wall_time=0.01)], self.config)
        self.assertFalse(gate["eligible"])
        self.assertTrue(any("optimum" in reason for reason in gate["reasons"]))

    def test_infeasibility_cannot_win_against_feasible_baseline(self):
        self.assertFalse(compare([row()], [row(status="infeasible", feasible=False, objective=None, wall_time=.01)], self.config)["eligible"])

    def test_lost_optimality_rejected_even_with_same_incumbent(self):
        self.assertFalse(compare([row()], [row(status="timelimit", gap=.2, wall_time=.1)], self.config)["eligible"])

    def test_actual_improvement_passes(self):
        self.assertTrue(compare([row()], [row(wall_time=1)], self.config)["eligible"])

    def test_zero_gap_requires_optimal_status_on_every_feasible_case(self):
        for gap in (0.0, 1e-10):
            stopped = row(instance_id="y", status="timelimit", gap=gap)
            verdict = compare([row(), stopped], [row(wall_time=.01), stopped], self.config)
            self.assertFalse(verdict["eligible"])
            self.assertTrue(any("did not prove optimality" in s for s in verdict["reasons"]))
            self.assertEqual(verdict["timed_pairs"], 1)

    def test_missing_reference_proof_or_infeasibility_cannot_inflate_speedup(self):
        baseline = row(status="timelimit", gap=.1)
        infeasible = row(instance_id="y", status="infeasible", feasible=False, objective=None)
        gate = compare([baseline, infeasible], [row(wall_time=.01), infeasible], self.config)
        self.assertFalse(gate["eligible"])
        self.assertEqual(gate["timed_pairs"], 0)

    def test_reference_time_limit_can_support_selection_without_a_measured_ratio(self):
        baseline = row(status="timelimit", gap=.1, solve_time=10.2, process_wall_time=14)
        candidate = row(process_wall_time=2)
        gate = compare([baseline], [candidate], self.config)
        self.assertTrue(gate["eligible"])
        self.assertIsNone(gate["speedup"])
        self.assertEqual(gate["censored_pairs"], 1)
        self.assertAlmostEqual(gate["selection_score"], 10.1 / 2.1)
        self.assertFalse(compare([baseline], [row(process_wall_time=11)], self.config)["eligible"])

    def test_positive_gap_policy_still_accepts_target_attainment(self):
        verdict = compare([row()], [row(status="gaplimit", gap=.005, wall_time=.1)],
                          {**self.config, "gap_limit": .01})
        self.assertTrue(verdict["eligible"])

    def test_startup_overhead_counts_in_speedup(self):
        self.assertFalse(compare([row(wall_time=.02, process_wall_time=1)],
                                 [row(wall_time=.001, process_wall_time=.99)], self.config)["eligible"])

    def test_cannot_turn_unbounded_reference_into_optimal_candidate(self):
        self.assertFalse(compare([row(status="unbounded", feasible=False, objective=None, gap=None)],
                                 [row(wall_time=.01)], self.config)["eligible"])

    def test_worse_maximization_incumbent_rejected(self):
        self.assertFalse(compare([row(objective_sense="maximize", status="timelimit", gap=.5)],
                                 [row(objective_sense="maximize", objective=9, wall_time=.1)], self.config)["eligible"])

    def test_unpaired_or_empty_data_rejected(self):
        self.assertFalse(compare([], [], self.config)["eligible"])
        self.assertFalse(compare([row()], [row(seed=1, wall_time=.1)], self.config)["eligible"])
