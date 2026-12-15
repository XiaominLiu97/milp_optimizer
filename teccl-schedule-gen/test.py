import unittest
import tempfile
from pathlib import Path

import numpy as np

from generate import benchmark, fingerprint, solve
from policy import Policy, examples, initialize, loss_grad
from simulator import Network, State, replay, rollout
from verify import verify


def cycle(chunks=1, delay=1):
    return dict(name="Cycle", nodes=3, chunks=chunks, epoch_seconds=.000625,
                links=[[i, (i+1) % 3, 1, delay] for i in range(3)])


class Tests(unittest.TestCase):
    def test_causality_and_pending(self):
        state = State(Network(cycle(delay=2)))
        send = [0, 0, 1, 0]
        forward = [0, 1, 2, 0]
        with self.assertRaises(ValueError):
            state.step([send, forward])
        state.step([send])
        for action in (send, forward):
            with self.assertRaises(ValueError):
                state.step([action])
        state.step([])
        state.step([forward])

    def test_capacity_and_duplicates(self):
        state = State(Network(cycle(chunks=2)))
        with self.assertRaises(ValueError):
            state.step([[0, 0, 1, 0], [0, 0, 1, 1]])
        graph = cycle()
        graph["links"].append([0, 2, 1, 1])
        state = State(Network(graph))
        state.step([[0, 0, 1, 0]])
        with self.assertRaises(ValueError):
            state.step([[0, 0, 2, 0], [0, 1, 2, 0]])

    def test_reject_invalid(self):
        for spec in (dict(cycle(), links=[]), dict(cycle(), switch_indices=[0]),
                     dict(cycle(), collective="AllToAll"), dict(cycle(), chunks=0)):
            with self.assertRaises(ValueError):
                Network(spec)
        with self.assertRaises(ValueError):
            replay(Network(cycle()), [[]])

    def test_relabel(self):
        a = cycle()
        a["links"][1][-1] = 2
        b = dict(a, links=[[2-i, 2-j, c, d] for i, j, c, d in reversed(a["links"])])
        self.assertEqual(fingerprint(a), fingerprint(b))

    def test_real_expert(self):
        for spec, optimum in ((cycle(delay=2), 4), (benchmark("Mesh", 1), 2)):
            row = solve(spec, 5)
            self.assertEqual(len(row["schedule"]), optimum)
            verify(Network(spec), row["schedule"])
            x, labels, *_ = examples([row])
            self.assertEqual(int(labels.sum()), spec["nodes"] * (spec["nodes"] - 1))
            self.assertTrue(np.isfinite(x).all())

    def test_gradients(self):
        rng = np.random.default_rng(1)
        params = initialize(5, rng)
        x = rng.normal(size=(18, 5))
        y = rng.integers(0, 2, size=18)
        for kind in ("flow", "bc"):
            _, grads = loss_grad(params, x, y, kind)
            for w, g in zip(params, grads):
                idx = np.unravel_index(np.abs(g).argmax(), g.shape)
                old = w[idx]
                w[idx] = old + 1e-6
                pos = loss_grad(params, x, y, kind)[0]
                w[idx] = old - 1e-6
                neg = loss_grad(params, x, y, kind)[0]
                w[idx] = old
                self.assertAlmostEqual((pos - neg) / 2e-6, g[idx], places=5)

    def test_checkpoint_and_rollout(self):
        net = Network(benchmark("Mesh", 2))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.npz"
            for kind, width in [("bc", 27), ("flow", 31)]:
                model = Policy(kind, initialize(width, np.random.default_rng(5)), np.zeros(27), np.ones(27), 42)
                model.save(path, 1)
                actions = rollout(net, model)
                self.assertEqual(actions, rollout(net, Policy.load(path, 42)))
                verify(net, actions)


if __name__ == "__main__":
    unittest.main()
