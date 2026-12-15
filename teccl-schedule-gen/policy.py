"""Shared candidate scorer and joint, conflict-conditioned flow matching."""
import json
from pathlib import Path

import numpy as np

from simulator import Network, State


def read_split(folder, split):
    folder = Path(folder)
    if not (folder / "COMPLETE").is_file():
        raise ValueError("Generation incomplete")
    rows = [json.loads(line) for line in (folder / f"{split}.jsonl").read_text().splitlines()]
    if not rows or any(row["split"] != split or not row["makespan_optimal"] for row in rows):
        raise ValueError(f"Invalid {split} split")
    return rows


def features(state, cand):
    """Use only the topology, slot and arrivals induced by earlier sends."""
    net, eta, t = state.net, state.eta, state.t
    n, c = net.n, net.chunks
    s, i, j, chunk = cand.T
    piece = s * c + chunk
    cap, delay = net.cap[i, j], net.delay[i, j]
    known, ready = np.isfinite(eta), eta <= t
    missing = ~known
    edge = i * n + j
    demand = j * (n * c) + piece
    contention = np.bincount(edge)[edge]
    choices = np.bincount(demand)[demand]
    incoming, outgoing = net.cap.sum(0), net.cap.sum(1)
    backlog = missing.sum(1) / incoming
    # Earliest uncongested arrival per (piece, GPU), including in-flight copies.
    earliest = (np.maximum(eta.T - t, 0)[:, :, None] + net.dist[None, :, :]).min(1)
    via = delay[:, None] + net.dist[j]
    useful = (via == earliest[piece]) & missing[:, piece].T
    downstream = (net.cap[j] > 0) & missing[:, piece].T
    # Number of alternate available pieces for other senders to the same GPU.
    by_receiver = np.bincount(j)[j]
    x = np.column_stack([
        cap, delay, delay - earliest[piece, j], contention / cap, choices,
        by_receiver / incoming[j], incoming[j], outgoing[j], outgoing[i],
        backlog[i], backlog[j], net.dist[s, j], net.dist[s, i],
        i == s, ready[:, piece].mean(0), known[:, piece].mean(0),
        missing[j].mean(1), missing[i].mean(1), downstream.sum(1),
        (downstream & useful).sum(1), useful.sum(1), (useful * via).max(1),
        earliest[piece].max(1), (useful * backlog).max(1),
        np.full(len(cand), t / net.lower), np.full(len(cand), ready.mean()), np.full(len(cand), c),
    ])
    return x, edge, demand


def examples(rows):
    xs, ys, edges, demands, slots = [], [], [], [], []
    offset = 0
    for row in rows:
        state = State(Network(row["spec"]))
        for actions in row["schedule"]:
            cand = state.candidates()
            if len(cand):
                x, e, d = features(state, cand)
                targets = set(map(tuple, actions))
                xs.append(x)
                ys.extend(float(tuple(a) in targets) for a in cand)
                edges.extend(e + offset)
                demands.extend(d + offset)
                slots.extend([len(xs) - 1] * len(x))
                offset += max(e.max(), d.max()) + 1
            state.step(actions)
        if not state.done:
            raise ValueError("Truncated demonstration")
    return np.vstack(xs), np.array(ys), np.array(edges), np.array(demands), np.array(slots)


def flow_inputs(x, edge, demand, z, tau):
    # Noisy competing sends share information within this slot, never across
    # demonstrations. Exclude the candidate itself from both aggregates.
    def others(group):
        return np.bincount(group, weights=z)[group] - z
    return np.column_stack([x, z, tau, others(edge), others(demand)])


def training_batch(batch, kind, rng):
    x, y, edge, demand, slot = batch
    if kind == "bc":
        return x, y
    tau = rng.beta(1.5, 1., size=slot[-1] + 1)[slot]
    noise = rng.standard_normal(len(y))
    target = 2 * y - 1
    z = (1 - tau) * noise + tau * target
    return flow_inputs(x, edge, demand, z, tau), target - noise


def initialize(width, rng):
    def weights(a, b):
        return rng.normal(0, np.sqrt(2 / a), (a, b))
    return [weights(width, 64), np.zeros(64), weights(64, 32), np.zeros(32),
            weights(32, 1), np.zeros(1)]


def forward(params, x):
    w, b, u, a, v, d = params
    h = np.maximum(0, x @ w + b)
    g = np.maximum(0, h @ u + a)
    return (g @ v + d).ravel(), h, g


def loss_grad(params, x, y, kind):
    pred, h, g = forward(params, x)
    if kind == "bc":
        loss = np.mean(np.logaddexp(0, pred) - pred * y)
        delta = 1 / (1 + np.exp(-np.clip(pred, -50, 50))) - y
    else:
        loss = np.mean((pred - y) ** 2)
        delta = 2 * (pred - y)
    out = delta[:, None] / len(x)
    dg = (out @ params[4].T) * (g > 0)
    dh = (dg @ params[2].T) * (h > 0)
    return float(loss), [x.T @ dh, dh.sum(0), h.T @ dg, dg.sum(0), g.T @ out, out.sum(0)]


class Policy:
    def __init__(self, kind, params, mean, scale, seed, draws=8, steps=4):
        self.kind, self.params, self.mean, self.scale = kind, params, mean, scale
        self.rng = np.random.default_rng(seed)
        self.draws, self.steps = draws, steps

    def __call__(self, state, cand):
        raw, edge, demand = features(state, cand)
        x = (raw - self.mean) / self.scale
        if self.kind == "bc":
            return forward(self.params, x)[0]
        # Independent joint samples. Replicas must not share conflict groups.
        x = np.tile(x, (self.draws, 1))
        stride = max(edge.max(), demand.max()) + 1
        offset = np.repeat(np.arange(self.draws) * stride, len(cand))
        edge = np.tile(edge, self.draws) + offset
        demand = np.tile(demand, self.draws) + offset
        z = self.rng.standard_normal(len(x))
        for k in range(self.steps):
            inputs = flow_inputs(x, edge, demand, z, np.full(len(z), k / self.steps))
            z += forward(self.params, inputs)[0] / self.steps
        return z.reshape(self.draws, len(cand)).mean(0)

    def save(self, path, epoch):
        np.savez(path, *self.params, kind=self.kind, mean=self.mean, scale=self.scale,
                 draws=self.draws, steps=self.steps, epoch=epoch)

    @classmethod
    def load(cls, path, seed):
        with np.load(path, allow_pickle=False) as a:
            return cls(str(a["kind"]), [a[f"arr_{i}"] for i in range(6)], a["mean"],
                       a["scale"], seed, int(a["draws"]), int(a["steps"]))
