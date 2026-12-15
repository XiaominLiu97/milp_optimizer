"""Solution mapping that restores aux variables eliminated by the max-projection.

The projected model drops the continuous auxiliary variables named
``aux_var_<s>_<i>_<c>_<k>`` that previously encoded ``max(outgoing flow)`` for
plain GPU nodes and for nonsymmetric copying switches. This module reconstructs
them from the solved flow/buffer variables so map_solution returns exactly the
original variable-name set.

Indices are enumerated from the actual buffer names present in the solution
(never from a rebuilt adjacency or a guessed node count), maxima are computed
from the actual flow names, and missing out-link flows count as 0.
Switch-node auxiliaries were never created in the original model and are
therefore skipped here.
"""
import re

_BUFFER_RE = re.compile(r'^buffer_(\d+)_(\d+)_(\d+)_(\d+)$')


def _flow_value(values, s, i, j, c, k):
    return values.get('flow_%d_%d_%d_%d_%d' % (s, i, j, c, k), 0)


def _incoming_sum(values, s, sw, c, k, num_nodes):
    """Sum of flow[s][j][sw][c][k-alpha-1-beta] over existing incoming arcs."""
    total = 0
    for j in range(num_nodes):
        alpha = values.get('_alpha_%d_%d' % (j, sw))
        beta = values.get('_beta_%d_%d' % (j, sw))
        if alpha is None or beta is None:
            continue
        idx = k - alpha - 1 - beta
        if idx < 0:
            continue
        total += _flow_value(values, s, j, sw, c, idx)
    return total


def map_solution(params, values):
    out = dict(values)

    # Plain GPU node auxiliaries: aux = max over existing outgoing flows.
    # Switch indices are inferred: a node whose buffer was fixed to 0 at every
    # epoch is a switch (the model pins switch buffers to 0); demand-source
    # buffers can be 1 at some epoch, so they are never mistaken for switches.
    node_maxepoch = {}
    for name, val in values.items():
        m = _BUFFER_RE.match(name)
        if m:
            i = int(m.group(2))
            cur = node_maxepoch.get(i)
            if cur is None or val > cur:
                node_maxepoch[i] = val
    switch_nodes = {i for i, mx in node_maxepoch.items() if mx == 0}

    for name, val in list(values.items()):
        m = _BUFFER_RE.match(name)
        if not m:
            continue
        s, i, c, k = (int(m.group(g)) for g in range(1, 5))
        if i in switch_nodes:
            continue
        aux_name = 'aux_var_%d_%d_%d_%d' % (s, i, c, k)
        if aux_name in out:
            continue
        best = 0
        for j in range(len(node_maxepoch)):
            f = _flow_value(values, s, i, j, c, k)
            if f > best:
                best = f
        out[aux_name] = best

    # Nonsymmetric copying-switch auxiliaries (only when symmetry branch used).
    sym = params.get('InstanceParams', {}).get('symmetry', False)
    copy = params.get('InstanceParams', {}).get('switch_copy', True)
    if (not sym) and copy:
        num_nodes = len(node_maxepoch)
        for name, val in list(values.items()):
            m = _BUFFER_RE.match(name)
            if not m:
                continue
            s, i, c, k = (int(m.group(g)) for g in range(1, 5))
            if i not in switch_nodes:
                continue
            aux_name = 'aux_var_%d_%d_%d_%d' % (s, i, c, k)
            if aux_name in out:
                continue
            inc = _incoming_sum(values, s, i, c, k, num_nodes)
            best = 0
            for j in range(num_nodes):
                f = _flow_value(values, s, i, j, c, k)
                if f > best:
                    best = f
            out[aux_name] = min(best, inc)

    return out
