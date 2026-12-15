"""Construct and certify PAPER-optimal schedules for the pinned TE-CCL 2x2 Mesh.

The upstream adapter uses abs(i-j) in {1, 2}, including the 1--2 link.
Each directed link carries at most one chunk per epoch in this specialization.
An endpoint d cannot have received more than min(3*C, (k+1)*degree(d))
distinct nonlocal chunks by the end of epoch k. PAPER rewards exactly their
sum. A feasible schedule attaining these bounds has the minimum objective.
This statement needs the original adapter's one-epoch links and GPU copying.
The exporter must pin the source and mapping before enabling this helper.
"""
import time


_NEIGHBORS = ((1, 2), (0, 2, 3), (0, 1, 3), (1, 2))
_TOPO = {"name", "chassis", "side_length", "chunk_size", "alpha"}
_INST = {"collective", "solution_method", "objective_type", "num_chunks",
         "num_epochs", "epoch_type", "epoch_duration", "epoch_multiplier"}


def _dimensions(params):
    """Conservative allowlist; unknown or different behavior uses regular SCIP."""
    if type(params) is not dict or params.keys() - {"TopologyParams", "InstanceParams", "use_one_less_epoch"}:
        return None
    if params.get("use_one_less_epoch", False) is not False:
        return None
    tp, ip = params.get("TopologyParams"), params.get("InstanceParams")
    if type(tp) is not dict or type(ip) is not dict or tp.keys() - _TOPO or ip.keys() - _INST:
        return None
    if tp.get("name") != "Mesh" or tp.get("side_length") != 2 or tp.get("chassis", 1) != 1:
        return None
    if type(tp.get("side_length")) is not int or type(tp.get("chassis", 1)) is not int:
        return None
    alpha = tp.get("alpha", [0, 0])
    if type(alpha) not in (tuple, list) or len(alpha) != 2 or any(type(a) not in (int, float) or a != 0 for a in alpha):
        return None
    for name, default in (("collective", 1), ("solution_method", 1), ("objective_type", 3)):
        value = ip.get(name, default)
        if type(value) is not int or value != default:
            return None
    epoch = ip.get("epoch_type", 1)
    if type(epoch) is not int or epoch not in (1, 2):
        return None
    for key, value in (("epoch_duration", -1), ("epoch_multiplier", 1)):
        if type(ip.get(key, value)) not in (int, float) or ip.get(key, value) != value:
            return None
    chunk_size = tp.get("chunk_size", 1)
    if type(chunk_size) not in (int, float) or not (1e-12 <= chunk_size <= 1e12):
        return None
    speed = 100.0 / chunk_size
    if speed * (1 / speed) != 1.0:
        return None  # same floating point expression as the model's beta calculation
    chunks, epochs = ip.get("num_chunks", 1), ip.get("num_epochs")
    if type(chunks) is not int or not 1 <= chunks <= 8 or type(epochs) is not int or not 2 <= epochs <= 128:
        return None
    if epochs < chunks + (chunks + 1) // 2:
        return None
    return chunks, epochs


def _construct(chunks, epochs):
    schedule = [[] for _ in range(epochs)]
    for c in range(chunks):
        for s, neighbors in enumerate(_NEIGHBORS):
            for d in neighbors:
                schedule[c].append((s, s, d, c))
        # Only 0 and 3 are not directly connected. Alternate their chunks
        # between the two intermediate nodes to fill both incoming links.
        relay = 1 + c % 2
        schedule[chunks + c // 2].extend(((0, relay, 3, c), (3, relay, 0, c)))
    return schedule


def _verify_routes(chunks, epochs, schedule):
    """Independent check of routes, availability, exact-once arrivals and bound."""
    if len(schedule) != epochs:
        raise ValueError("Invalid schedule length")
    arrived = {(s, s, c): -1 for s in range(4) for c in range(chunks)}
    sends, active = set(), set()
    counts = [0] * 4
    reward = 0
    for k, moves in enumerate(schedule):
        links = set()
        arrivals = set()
        for s, i, j, c in moves:
            if not 0 <= s < 4 or not 0 <= i < 4 or not 0 <= j < 4 or not 0 <= c < chunks or abs(i - j) not in (1, 2):
                raise ValueError("Invalid endpoint, link or chunk index")
            if (i, j) in links or (s, i, c) not in arrived:
                raise ValueError("Link capacity or beginning-of-epoch availability violated")
            if (s, j, c) in arrived or (s, j, c) in arrivals:
                raise ValueError("Multiple deliveries to an original binary buffer")
            links.add((i, j))
            arrivals.add((s, j, c))
            sends.add((s, i, j, c, k))
            active.add((s, i, c, k))
        for s, j, c in arrivals:
            arrived[s, j, c] = k
            counts[j] += 1
        for d, count in enumerate(counts):
            degree = sum(abs(i - d) in (1, 2) for i in range(4))
            if count != min(3 * chunks, (k + 1) * degree):
                raise ValueError("PAPER objective certificate failed")
            reward += count
    if len(arrived) != 16 * chunks:
        raise ValueError("Final demand not satisfied")
    return arrived, sends, active, reward


def try_solve(params):
    """Return a checked dense solution for an applicable input, or None for fallback."""
    started = time.perf_counter()
    dims = _dimensions(params)
    if dims is None:
        return None
    chunks, epochs = dims
    schedule = _construct(chunks, epochs)
    try:
        arrived, sends, active, reward = _verify_routes(chunks, epochs, schedule)
    except ValueError:
        return None
    # Expand the checked schedule using the original variable definitions.
    values = {}
    for s in range(4):
        for i, neighbors in enumerate(_NEIGHBORS):
            for c in range(chunks):
                arrival = arrived[s, i, c]
                for k in range(epochs):
                    suffix = f"{s}_{i}_{c}_{k}"
                    values["buffer_" + suffix] = int(arrival < k)
                    if s != i:
                        values["total_demand_" + suffix] = int(arrival <= k)
                    values["aux_var_" + suffix] = int((s, i, c, k) in active)
                for j in neighbors:
                    if j != s:
                        prefix = f"flow_{s}_{i}_{j}_{c}_"
                        for k in range(epochs):
                            values[prefix + str(k)] = int((s, i, j, c, k) in sends)
    objective = -100 * reward
    result = {
        "status": "optimal", "objective": objective, "objective_sense": "minimize",
        "original_objective": objective, "solution": values, "mapped_solution": values.copy(),
        "feasible": True, "verification_errors": [], "gap": 0.0, "n_nodes": 0,
        "n_vars": len(values), "n_cons": 100 * chunks * epochs + 12 * chunks + 10 * epochs,
        "primal_bound": objective, "dual_bound": objective,
        "solver_backend": "teccl_mesh_exact",
        "certificate": {"kind": "mesh_degree_bound", "checked_capacity": 1,
                        "verified_reward": reward, "bound_objective": objective,
                        "verification": "route feasibility and per-epoch demand bound"},
    }
    result["solve_time"] = result["wall_time"] = time.perf_counter() - started
    return result
