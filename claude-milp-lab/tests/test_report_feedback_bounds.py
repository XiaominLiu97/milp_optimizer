import copy
import json
import unittest

from milp_lab.orchestrator import feedback_history, reporter_feedback


def byte_size(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


class ReportFeedbackBoundsTests(unittest.TestCase):
    def test_oversized_newest_record_keeps_outcome_and_older_feedback(self):
        latest = {"name": "r20-formulation", "round_id": 20, "status": "evaluated", "selected": False,
                  "proposal_summary": "Large reformulation", "review": "Rejected validity argument",
                  "assumptions": ["proof " * 1000] * 20, "risks": ["risk " * 1000] * 20,
                  "train": {"eligible": False, "speedup": 1.2, "reasons": ["invalid domain " * 400] * 20}}
        history = [{"name": "r19-tuning", "round_id": 19, "status": "no_change"}, latest]
        before = copy.deepcopy(history)
        compact = feedback_history(history)
        self.assertEqual([row["name"] for row in compact], ["r19-tuning", "r20-formulation"])
        self.assertEqual(compact[-1]["status"], "evaluated")
        self.assertFalse(compact[-1]["train"]["eligible"])
        self.assertTrue(compact[-1]["feedback_truncated"])
        self.assertLessEqual(byte_size(compact), 60000)
        self.assertEqual(history, before)

    def test_unicode_feedback_obeys_byte_budget_and_retains_latest(self):
        history = [{"name": f"r{index}", "status": "no_change", "proposal_summary": "约束" * 10000}
                   for index in range(100)]
        compact = feedback_history(history)
        self.assertLessEqual(byte_size(compact), 60000)
        self.assertLessEqual(len(compact), 60)
        self.assertEqual(compact[-1]["name"], "r99")
        self.assertEqual(feedback_history(history, max_records=0), [])

    def test_reporter_bounds_history_all_upstream_and_keeps_older_finalist_review(self):
        full_source_marker = "FULL_GENERATED_SOURCE_MUST_NOT_ENTER_REPORTER"
        history = [{"name": f"r{index}-candidate", "round_id": index, "status": "no_change",
                    "assumptions": ["长证明" * 1500] * 20, "risks": ["长风险" * 1500] * 20}
                   for index in range(1, 51)]
        reviews = {f"r{index}-candidate": {"summary": f"review {index} " + "解释" * 2000,
                   "approve": index == 1, "assumptions": ["论据" * 2000] * 20,
                   "risks": ["风险" * 2000] * 20, "files": [{"path": "model.py", "content": full_source_marker}]}
                   for index in range(1, 51)}
        upstream = {"verifier": {"reviews": reviews}}
        upstream.update({f"direct-proposer-{index}": {"summary": "x" * 15000, "approve": True,
                        "assumptions": ["a" * 3000] * 20, "risks": [],
                        "files": [{"path": "model.py", "content": full_source_marker * 1000}]}
                         for index in range(24)})
        history_view, upstream_view, counts = reporter_feedback(history, reviews, "r1-candidate", upstream, "verifier")
        self.assertLessEqual(byte_size(history_view), 60000)
        self.assertLessEqual(byte_size(upstream_view), 30000)
        packet = upstream_view["verifier"]
        self.assertLessEqual(byte_size(packet), 20000)
        self.assertIn("r1-candidate", packet["reviews"])
        self.assertIn("r50-candidate", packet["reviews"])
        self.assertTrue(packet["reviews"]["r1-candidate"]["approve"])
        self.assertFalse(packet["reviews"]["r50-candidate"]["approve"])
        self.assertNotIn(full_source_marker, json.dumps(upstream_view))
        self.assertEqual(counts["history_records_total"], 50)
        self.assertEqual(counts["history_records_prepared"], len(history_view))
        self.assertTrue(counts["history_compacted"])
        self.assertEqual(counts["reviews_total"], 50)
        self.assertEqual(counts["reviews_prepared"], len(packet["reviews"]))
        self.assertLessEqual(counts["reviews_prepared"], 10)
        self.assertEqual(counts["upstream_nodes_total"], len(upstream))
        self.assertEqual(counts["upstream_nodes_prepared"], len(upstream_view))
        self.assertLess(counts["upstream_nodes_prepared"], counts["upstream_nodes_total"])
        # Original response artifacts remain complete and unchanged.
        self.assertEqual(reviews["r1-candidate"]["files"][0]["content"], full_source_marker)
        self.assertEqual(len(reviews["r1-candidate"]["assumptions"]), 20)

    def test_baseline_without_review_does_not_invent_approval(self):
        history, upstream, counts = reporter_feedback([], {}, "baseline", {"verifier": {}}, "verifier")
        self.assertEqual(history, [])
        self.assertEqual(upstream["verifier"]["reviews"], {})
        self.assertFalse(upstream["verifier"]["selected_finalist_review_available"])
        self.assertEqual(counts["reviews_total"], 0)


if __name__ == "__main__":
    unittest.main()
