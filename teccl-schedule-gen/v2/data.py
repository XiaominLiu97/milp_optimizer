"""Sparse binary action tensor, indexed by legal (source, sender, receiver, chunk)."""
import json
from pathlib import Path

import numpy as np
import torch

from simulator import Network, State


def read(folder, split):
    path = Path(folder)
    if not (path / "COMPLETE").is_file():
        raise ValueError("Incomplete dataset")
    rows = [json.loads(line) for line in (path / (split + ".jsonl")).read_text().splitlines()]
    if not rows or any(r["split"] != split or not r["makespan_optimal"] for r in rows):
        raise ValueError("Invalid split")
    return rows


def encode(state, actions):
    net, eta = state.net, state.eta
    ready, missing = eta <= state.t, np.isinf(eta)
    status = np.stack([ready, missing, ~(ready | missing),
                       np.eye(net.n).repeat(net.chunks, axis=1)], -1).astype("f")
    links = np.stack([net.cap, net.delay, net.cap.T, net.delay.T], -1).astype("f")
    s, i, j, c = actions.T
    piece = s * net.chunks + c
    indices = np.stack([s, i, j, piece], -1)
    receiver = j[:, None] == j
    same = piece[:, None] == piece
    rel = np.stack([receiver & (i[:, None] == i), receiver & same, receiver, same], -1)
    return status, links, indices, rel.astype("f")


def demonstrations(rows):
    examples = []
    for row in rows:
        state = State(Network(row["spec"]))
        for sent in row["schedule"]:
            candidates = state.candidates()
            if len(candidates):
                positive = set(map(tuple, sent))
                label = np.array([1 if tuple(a) in positive else -1 for a in candidates], dtype="f")
                examples.append((*encode(state, candidates), label))
            state.step(sent)
        if not state.done:
            raise ValueError("Invalid expert trajectory")
    return examples


def batch(items):
    b = len(items)
    n = max(len(r[0]) for r in items)
    p = max(r[0].shape[1] for r in items)
    k = max(len(r[2]) for r in items)
    status = np.zeros((b, n, p, 4), "f")
    links = np.zeros((b, n, n, 4), "f")
    nodes = np.zeros((b, n), bool)
    indices = np.zeros((b, k, 4), "int64")
    rel = np.zeros((b, k, k, 4), "f")
    mask = np.zeros((b, k), bool)
    y = np.zeros((b, k), "f")
    for r, (x, l, ids, relations, target) in enumerate(items):
        m, q, _ = x.shape
        size = len(ids)
        status[r, :m, :q] = x
        links[r, :m, :m] = l
        nodes[r, :m] = True
        indices[r, :size] = ids
        rel[r, :size, :size] = relations
        mask[r, :size] = True
        y[r, :size] = target
    return tuple(map(torch.from_numpy, (status, links, nodes, indices, rel, mask, y)))


def single(state, candidates):
    x, links, ids, rel = encode(state, candidates)
    return tuple(torch.from_numpy(a).unsqueeze(0) for a in
                 (x, links, np.ones(len(x), bool), ids, rel, np.ones(len(ids), bool)))
