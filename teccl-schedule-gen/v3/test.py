import itertools
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import torch

from simulator import Network, State, replay
from v2.infer import load, valid_blocks
from .infer import WEIGHTS, draw, run
from .project import Slot


def triangle():
    return dict(nodes=3, chunks=1, links=[[i,j,1,1] for i in range(3) for j in range(3) if i != j])


class ConstraintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.model = load(WEIGHTS)
        cls.spec = json.loads(Path("example.json").read_text())

    def test_augmenting_path_beats_local_choice(self):
        state = State(Network(triangle()))
        state.step([[0,0,1,0], [1,1,0,0], [2,2,0,0], [2,2,1,0]])
        slot = Slot(state)
        self.assertEqual(slot.actions.tolist(), [[0,0,2,0],[1,0,2,0],[0,1,2,0],[1,1,2,0]])
        # Picking the largest entry first would yield 0.99+0.01, not 0.90+0.85.
        pick = slot.project([.99, .90, .85, .01])
        self.assertEqual(pick.tolist(), [False,True,True,False])
        state.step(slot.actions[pick].tolist())
        self.assertTrue(state.done)

    def test_exhaustive(self):
        rng = np.random.default_rng(82)
        for chunks in (1,2):
            spec = triangle()
            spec["chunks"] = chunks
            spec["links"][0][2] = 2
            state = State(Network(spec))
            while not state.done:
                slot = Slot(state)
                p = rng.random(slot.size)
                selected = slot.project(p)
                if slot.size <= 13:
                    all_sets = np.array(list(itertools.product([False,True],repeat=slot.size)))
                    feasible = all_sets[valid_blocks(state.net, slot.actions, all_sets).all(1)]
                    best = max((int(a.sum()),float(p[a].sum())) for a in feasible)
                    self.assertEqual(int(selected.sum()), best[0])
                    self.assertAlmostEqual(float(p[selected].sum()), best[1])
                state.step(slot.actions[selected].tolist())

    def test_pending_and_wait(self):
        net = Network(dict(nodes=2,chunks=1,links=[[0,1,5,3],[1,0,1,3]]))
        state = State(net)
        slot = Slot(state)
        state.step(slot.actions[slot.project([0.,0.])].tolist())
        for _ in range(2):
            slot = Slot(state)
            self.assertFalse(slot.project([]).any())
            state.step([])
        self.assertTrue(state.done)

    def test_no_legal_probability_failure(self):
        with patch.object(self.model, "predict", side_effect=lambda ctx, rel, mask, z, t: torch.full_like(z,-1000.)):
            replay(Network(self.spec), run(self.model, self.spec))

    def test_no_greedy_or_retries(self):
        audit = []
        def inspect(state, group):
            self.assertTrue(group)
            check = State(state.net)
            check.eta = state.eta.copy()
            check.t = state.t
            check.step(group)
            audit.append(state.t)
        with patch("simulator.project",side_effect=AssertionError), patch("simulator.rollout",side_effect=AssertionError), patch("v2.infer.propose",side_effect=AssertionError), patch.object(self.model,"draw",side_effect=AssertionError):
            plan = run(self.model, self.spec, audit=inspect)
        self.assertEqual(audit, [i for i,group in enumerate(plan) if group for _ in range(4)])
        replay(Network(self.spec),plan)

    def test_feedback(self):
        state = State(Network(self.spec))
        slot = Slot(state)
        inputs = []
        class Noise:
            calls = 0
            def standard_normal(self, shape, dtype):
                self.calls += 1
                return np.zeros(shape, dtype)
        rng = Noise()
        def predict(ctx, rel, mask, z, t):
            inputs.append(z.clone())
            return torch.zeros_like(z)
        with patch.object(self.model,"predict",side_effect=predict):
            choice = draw(self.model,state,slot,rng,4)
        self.assertEqual(rng.calls,1)
        self.assertEqual(len(inputs),4)
        expected = torch.tensor(choice).float()*2-1
        for i,x in enumerate(inputs):
            torch.testing.assert_close(x[0], expected*(i/4))

    def test_unsupported(self):
        for bad in (dict(triangle(),switch_indices=[0]), dict(triangle(),collective="AllToAll"),
                    dict(triangle(),links=[[0,1,1,1]]), dict(triangle(),links=[[0,1,.5,1]])):
            with self.assertRaises(ValueError):
                Network(bad)


if __name__ == "__main__":
    unittest.main()
