"""Discrete AllGather with direct GPU links. Actions use TE-CCL's (s,i,j,c)."""
from collections import Counter

import numpy as np


class Network:
    def __init__(self, spec):
        self.spec = spec
        self.n, self.chunks = spec["nodes"], spec["chunks"]
        if any(type(x) is not int or x < 1 for x in (self.n, self.chunks)) or self.n < 2:
            raise ValueError("Expected >=2 GPUs and >=1 chunk per GPU")
        if spec.get("switch_indices") or spec.get("collective", "AllGather") != "AllGather":
            raise ValueError("Only direct GPU AllGather is supported")
        n = self.n
        self.cap = np.zeros((n, n), int)
        self.delay = np.zeros((n, n), int)
        for i, j, cap, delay in spec["links"]:
            if (any(type(x) is not int for x in (i, j, cap, delay))
                    or not 0 <= i < n or not 0 <= j < n or i == j
                    or min(cap, delay) < 1 or self.cap[i, j]):
                raise ValueError(f"Invalid link {(i, j, cap, delay)}")
            self.cap[i, j], self.delay[i, j] = cap, delay
        dist = np.where(self.cap, self.delay, np.inf)
        np.fill_diagonal(dist, 0)
        for k in range(n):
            dist = np.minimum(dist, dist[:, k, None] + dist[None, k, :])
        if not np.isfinite(dist).all():
            raise ValueError("AllGather requires a strongly connected graph")
        self.dist = dist
        self.volume = (n - 1) * self.chunks
        self.lower = int(dist.max())
        # Each GPU must receive (n-1)*C chunks by the last arrival.
        while (self.cap * np.maximum(0, self.lower + 1 - self.delay)).sum(0).min() < self.volume:
            self.lower += 1


class State:
    def __init__(self, net):
        self.net = net
        self.t = 0
        # Known arrival times only. Unscheduled deliveries are unknown.
        self.eta = np.where(np.eye(net.n, dtype=bool).repeat(net.chunks, axis=1), 0., np.inf)

    @property
    def done(self):
        return bool((self.eta <= self.t).all())

    def candidates(self):
        i, j = np.nonzero(self.net.cap)
        edge, piece = np.nonzero((self.eta[i] <= self.t) & np.isinf(self.eta[j]))
        return np.column_stack((piece // self.net.chunks, i[edge], j[edge], piece % self.net.chunks))

    def step(self, actions):
        if self.done:
            raise ValueError("Schedule extends beyond completion")
        legal = set(map(tuple, self.candidates()))
        load, arrivals = Counter(), {}
        for s, i, j, c in actions:
            key = j, s * self.net.chunks + c
            load[i, j] += 1
            if (s, i, j, c) not in legal or key in arrivals or load[i, j] > self.net.cap[i, j]:
                raise ValueError(f"Illegal send at slot {self.t}: {(s,i,j,c)}")
            arrivals[key] = self.t + self.net.delay[i, j]
        for key, when in arrivals.items():
            self.eta[key] = when
        self.t += 1


def replay(net, schedule):
    state = State(net)
    for actions in schedule:
        state.step(actions)
    if not state.done:
        raise ValueError("Incomplete schedule")
    return state


def project(net, candidates, scores):
    """Maximal parallel set in priority order, with deterministic ties."""
    remaining = net.cap.copy()
    used, actions = set(), []
    order = np.argsort(-np.asarray(scores), kind="stable")
    for s, i, j, c in candidates[order].tolist():
        if remaining[i, j] and (s, j, c) not in used:
            remaining[i, j] -= 1
            used.add((s, j, c))
            actions.append([s, i, j, c])
    return actions


def rollout(net, rank=None):
    state, schedule = State(net), []
    # On a connected graph a maximal policy delivers at least one new
    # chunk every max(delay) slots until all demands are met.
    limit = net.volume * net.n * int(net.delay.max())
    while not state.done:
        if state.t >= limit:
            raise RuntimeError("Rollout stalled")
        cand = state.candidates()
        if len(cand) and rank is not None:
            scores = rank(state, cand)
        else:
            scores = -net.delay[cand[:, 1], cand[:, 2]]
        actions = project(net, cand, scores)
        state.step(actions)
        schedule.append(actions)
    return schedule
