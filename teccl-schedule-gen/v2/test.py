import json
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np
import torch

from simulator import Network, State, replay
from .data import single, demonstrations, batch, read
from .model import JointFlow
from .train import objective
from .infer import propose, load, valid_blocks, run


class TestV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.spec = json.loads(Path("example.json").read_text())
        cls.model = load("v2/outputs_full/selected.pt")

    def test_masks(self):
        net = Network(self.spec)
        a = np.array([[0,0,1,0], [0,0,1,1], [0,2,1,0], [1,1,2,0]])
        samples = np.array([[1,1,0,1],[1,0,1,0],[0,1,1,0]], dtype=bool)
        ok = valid_blocks(net, a, samples)
        self.assertEqual(ok[:,1].tolist(), [False, False, True])
        self.assertTrue(ok[:,2].all())

    def test_reject_whole_receiver(self):
        net = Network(self.spec)
        state = State(net)
        a = np.array([[0,0,1,0],[0,0,1,1],[1,1,2,0]])
        with patch.object(self.model, "draw", side_effect=[torch.tensor([[True,True,True]]),
                                                          torch.tensor([[False,True,False]])]):
            sends, tries = propose(self.model, state, a, np.random.default_rng(0), 4, "resample", 2)
        self.assertEqual(tries, 1)
        self.assertEqual(sends, a[1:].tolist())

    def test_fail_closed(self):
        state = State(Network(self.spec))
        with patch.object(self.model, "draw", side_effect=lambda x, z, steps: torch.ones_like(z).bool()):
            self.assertEqual(run(self.model, self.spec)["failure"], "conflict")
            self.assertEqual(run(self.model, self.spec, mode="resample", attempts=3)["failure"], "retry_limit")
        with patch.object(self.model, "draw", side_effect=lambda x, z, steps: torch.zeros_like(z).bool()):
            self.assertEqual(run(self.model, self.spec)["failure"], "slot_limit")

    def test_permutation(self):
        st = State(Network(self.spec))
        a = st.candidates()
        ids = np.random.default_rng(0).permutation(len(a))
        z = torch.randn(1,len(a))
        t = torch.tensor([[.45]])
        one = self.model(*single(st,a), z,t)
        two = self.model(*single(st,a[ids]), z[:,ids],t)
        torch.testing.assert_close(one[:,ids], two, atol=2e-5, rtol=1e-5)

    def test_gradients(self):
        data = demonstrations(read("data","train")[:4])
        for endpoint in (False,True):
            m = JointFlow(endpoint=endpoint)
            loss = objective(m, batch(data))
            loss.backward()
            for parameter in m.parameters():
                self.assertTrue(torch.isfinite(parameter.grad).all())

    def test_no_greedy(self):
        with patch("simulator.project", side_effect=AssertionError), patch("simulator.rollout", side_effect=AssertionError), patch("numpy.argsort", side_effect=AssertionError):
            for mode in ("raw", "resample"):
                out = run(self.model, self.spec, mode=mode)
                self.assertEqual(out, run(self.model, self.spec, mode=mode))
                if out["feasible"]:
                    replay(Network(self.spec), out["schedule"])

    def test_padding(self):
        items = demonstrations(read("data","train")[:4])
        x = batch(items)
        z, t = x[-1], torch.zeros(len(items),1)
        result = self.model(*x[:-1], z, t)
        for idx, item in enumerate(items):
            one = batch([item])
            expected = self.model(*one[:-1], one[-1], t[:1])
            torch.testing.assert_close(expected[0], result[idx,:len(item[2])], atol=2e-5, rtol=1e-5)


if __name__ == "__main__":
    unittest.main()
