"""One noise vector per active communication slot, with exact endpoint feedback."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from simulator import Network, State, replay
from v2.data import single
from v2.infer import load
from .project import Slot

WEIGHTS = Path(__file__).resolve().parents[1] / "v2/outputs_full/selected.pt"


@torch.inference_mode()
def draw(model, state, slot, rng, steps=4, audit=None):
    if not model.endpoint or steps < 1:
        raise ValueError("Expected endpoint-trained DiT and at least one integration step")
    x, links, nodes, ids, relations, mask = single(state, slot.actions)
    ctx = model.graph(x, links, nodes, ids, relations)
    z = torch.from_numpy(rng.standard_normal((1, slot.size), dtype=np.float32))
    for k in range(steps):
        time = z.new_full((1, 1), k / steps)
        logits = model.predict(ctx, relations, mask, z, time)
        chosen = slot.project(logits.sigmoid().numpy()[0])
        if audit is not None:
            audit(state, slot.actions[chosen].tolist())
        # Replace the unconstrained endpoint by an integral feasible endpoint
        # BEFORE advancing the flow. dt/(1-t) equals 1/(steps-k).
        endpoint = torch.from_numpy(chosen).unsqueeze(0).float().mul_(2).sub_(1)
        z = z + (endpoint - z) / (steps - k)
    return chosen


def decide(model, state, rng, steps=4, audit=None):
    slot = Slot(state)
    if not slot.size:
        return []
    if model is None:  # Explicit ablation only. No fallback from model failures.
        chosen = slot.project(np.zeros(slot.size))
    else:
        chosen = draw(model, state, slot, rng, steps, audit)
    return slot.actions[chosen].tolist()


def run(model, spec, seed=42, steps=4, audit=None):
    state = State(Network(spec))
    rng = np.random.default_rng(seed)
    schedule = []
    # A new delivery occurs within D slots whenever unfinished. This cap is a
    # conservative termination bound, independent of the reference makespan.
    limit = state.net.n * state.net.volume * int(state.net.delay.max())
    while not state.done:
        if state.t >= limit:
            raise RuntimeError("Exceeded progress bound")
        actions = decide(model, state, rng, steps, audit)
        state.step(actions)
        schedule.append(actions)
    return schedule


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--spec", type=Path, default=Path("example.json"))
    p.add_argument("--out", type=Path)
    p.add_argument("--weights", type=Path, default=WEIGHTS)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--steps", type=int, default=4)
    args = p.parse_args()
    torch.set_num_threads(1)
    spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    plan = run(load(args.weights), spec, args.seed, args.steps)
    replay(Network(spec), plan)
    result = dict(spec=spec, slots=len(plan), seed=args.seed, steps=args.steps,
                  schedule=plan, simulated_replay=True)
    if args.out:
        args.out.write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
