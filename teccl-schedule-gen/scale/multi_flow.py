"""Instrument the original V3 rollout without changing the action sampler."""
import numpy as np
from simulator import Network, State
from v3.infer import draw
from v3.project import Slot


def rollout(model, spec, progress):
    state = State(Network(spec))
    rng = np.random.default_rng(42)
    schedule = []
    limit = state.net.n * state.net.volume * int(state.net.delay.max())
    while not state.done:
        if state.t >= limit:
            raise RuntimeError("Exceeded progress bound")
        slot = Slot(state)
        progress[1] = max(progress[1], slot.size)
        actions = []
        if slot.size:
            chosen = draw(model, state, slot, rng, steps=4)
            actions = slot.actions[chosen].tolist()
        state.step(actions)
        schedule.append(actions)
        progress[0] = state.t
        del slot
    return schedule
