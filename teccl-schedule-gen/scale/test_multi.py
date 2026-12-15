"""Regression tests for the multi-chunk evaluator, independent of saved results."""
import unittest
import torch
from v3.infer import WEIGHTS, run, load
from .multi import cases
from .multi_flow import rollout
from .multi_proof import cycle
from .suite import check, graph
from .certify import lower_bound


class MultiTests(unittest.TestCase):
    def test_inputs_reuse_links(self):
        rows=dict(cases())
        self.assertEqual(len(rows),54)
        for spec in rows.values():
            self.assertIn(spec["chunks"],(2,4,8))
            self.assertEqual(spec | {"chunks":1},graph(spec["nodes"],spec["name"]))

    def test_checker_tracks_chunks(self):
        spec=graph(16,"ring") | {"chunks":2}
        plan=cycle(spec)
        self.assertEqual(check(spec,plan),480)
        self.assertEqual(len(plan),lower_bound(spec))
        with self.assertRaises(ValueError):
            check(spec,plan[:-1])
        with self.assertRaises(ValueError):
            check(spec,[[[s,i,j,0] for s,i,j,c in slot] for slot in plan])
        plan[0].append(plan[0][0])
        with self.assertRaises(ValueError):
            check(spec,plan)

    def test_v3_identical_to_original(self):
        torch.set_num_threads(1)
        model=load(WEIGHTS)
        for c in (1,2,4,8):
            spec=graph(16,"directed-A") | {"chunks":c}
            # Small directed ring with non-unit delays also exercises in-flight state.
            spec.update(nodes=4,links=[[i,(i+1)%4,1,1+i%2] for i in range(4)])
            progress=[0,0]
            plan=rollout(model,spec,progress)
            self.assertEqual(plan,run(model,spec,seed=42,steps=4))
            self.assertEqual(progress[0],len(plan))
            self.assertEqual(check(spec,plan),12*c)


if __name__=="__main__":
    unittest.main()
