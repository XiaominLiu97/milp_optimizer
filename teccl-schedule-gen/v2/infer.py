"""Closed-loop inference. Uses no solver, action ranking or optimization."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from simulator import Network, State, replay
from .data import single
from .model import JointFlow


def load(path):
    payload = torch.load(path, map_location="cpu", weights_only=True)
    model = JointFlow(endpoint=payload.get("endpoint", False))
    model.load_state_dict(payload.get("weights", payload))
    return model.eval()


def valid_blocks(net, actions, samples):
    """Check entire receiver blocks in parallel. No candidate within a block is edited."""
    s, i, j, c = actions.T
    link = i * net.n + j
    demand = j * net.n * net.chunks + s * net.chunks + c
    rows, cols = np.nonzero(samples)
    count = len(samples)
    loads = np.zeros((count, net.n ** 2), np.int32)
    copies = np.zeros((count, net.n ** 2 * net.chunks), np.int32)
    np.add.at(loads, (rows, link[cols]), 1)
    np.add.at(copies, (rows, demand[cols]), 1)
    overload = (loads.reshape(count, net.n, net.n) > net.cap).any(1)
    duplicate = (copies.reshape(count, net.n, -1) > 1).any(2)
    return ~(overload | duplicate)


def propose(model, state, actions, rng, steps, mode, attempts):
    inputs = single(state, actions)
    def draw(count):
        noise = torch.from_numpy(rng.standard_normal((count, len(actions)), dtype=np.float32))
        return model.draw(inputs, noise, steps).numpy()

    first = draw(1)
    ok = valid_blocks(state.net, actions, first)[0]
    if ok.all():
        return actions[first[0]].tolist(), 0
    if mode == "raw":
        return None, 0
    # In this direct-link formulation there are no cross-receiver constraints.
    # Rejection sampling accepts the first legal JOINT block for each receiver.
    # Simultaneous decisions all use the same frozen pre-slot state.
    chosen = first[0].copy()
    dest = actions[:, 2]
    used = 1
    while not ok.all() and used < attempts:
        size = min(4, attempts - used)
        trial = draw(size)
        valid = valid_blocks(state.net, actions, trial)
        for sample, passes in zip(trial, valid):
            take = (passes & ~ok)[dest]
            chosen[take] = sample[take]
            ok |= passes
        used += size
    if not ok.all():
        return None, used - 1
    return actions[chosen].tolist(), used - 1


@torch.inference_mode()
def run(model, spec, seed=42, mode="raw", steps=4, attempts=33):
    if mode not in ("raw", "resample") or min(steps, attempts) < 1:
        raise ValueError("Invalid inference settings")
    net = Network(spec)
    state = State(net)
    schedule = []
    extras = 0
    conflicts = 0
    reason = None
    rng = np.random.default_rng(seed)
    # A bounded rollout uses only a structural lower bound and the link delays.
    limit = 4 * net.lower + 2 * int(net.delay.max())
    while not state.done and state.t < limit:
        actions = state.candidates()
        if len(actions):
            sent, retries = propose(model, state, actions, rng, steps, mode, attempts)
            extras += retries
            conflicts += int(retries > 0 or sent is None)
            if sent is None:
                reason = "conflict" if mode == "raw" else "retry_limit"
                break
        else:
            sent = []
        state.step(sent)
        schedule.append(sent)
    if not state.done and reason is None:
        reason = "slot_limit"
    return dict(feasible=state.done, slots=state.t if state.done else None, failure=reason,
                retries=extras, conflict_slots=conflicts, schedule=schedule)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--spec", type=Path, default=Path("example.json"))
    p.add_argument("--out", type=Path)
    p.add_argument("--weights", type=Path, default=Path("v2/outputs/selected.pt"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--mode", choices=["raw", "resample"], default="raw")
    args = p.parse_args()
    torch.set_num_threads(1)
    spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    result = run(load(args.weights), spec, args.seed, args.mode)
    if result["feasible"]:
        replay(Network(spec), result["schedule"])
    result.update(mode=args.mode, seed=args.seed, spec=spec)
    if args.out:
        args.out.write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
