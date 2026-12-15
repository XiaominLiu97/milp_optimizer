"""Generate a native SCIP candidate for the pinned two-chassis TE-CCL NDv2 model."""
import hashlib
import inspect
import json
from pathlib import Path

from .storage import _write_candidate, sources


REFERENCE_MODEL = "22b2e936936e04057b919dbec4cf8895363572ef6c498cff5497f6d87659a4d4"
REFERENCE_MAPPING = "0a8ed60e3900e96d7fb309299a3d5176b617f5c7bfd5a44fd28787f6c5e94f0b"


def map_ndv2_solution(params, values):
    result = dict(values)
    topo = params.get("TopologyParams", {})
    if topo.get("name") != "NDv2" or topo.get("chassis", 1) != 2:
        return result
    # On this particular native graph only node 0 is a switch. Its auxiliary
    # (if switch_copy is on) survives unchanged, including under symmetry.
    maxima = {}
    for key in values:
        if key.startswith("buffer_"):
            suffix = key.removeprefix("buffer_")
            if suffix.split("_")[1] != "0":
                maxima[suffix] = 0.0
    for key, val in values.items():
        if key.startswith("flow_"):
            s, i, j, c, k = key.removeprefix("flow_").split("_")
            if i != "0":
                suffix = "_".join((s, i, c, k))
                maxima[suffix] = max(maxima[suffix], val)
        elif key.startswith("total_demand_"):
            s, d, c, terminal = key.removeprefix("total_demand_").split("_")
            for k in range(int(terminal)):
                result[f"total_demand_{s}_{d}_{c}_{k}"] = values[f"buffer_{s}_{d}_{c}_{k+1}"]
    result.update({"aux_var_" + suffix: value for suffix, value in maxima.items()})
    return result


def add_ndv2_bridge_cuts(f):
    """A remote receipt requires an earlier crossing of its unique directed bridge.

    dist is a relaxation of earliest possession/forwarding time. Capacity
    competition and immediate switch forwarding restrictions can only delay
    those times. This derivation uses the discrete link rules of this specific
    model, including zero additional epochs for an instantaneous switch egress.
    No symmetry or replication assumptions about the returned schedule are used.
    """
    n = f.num_nodes
    if n != 16 or f.topology.switch_indices != [0]:
        raise ValueError("Unexpected native two-chassis NDv2 graph")
    delay = {}
    inf = 10**12
    dist = [[0 if i == j else inf for j in range(n)] for i in range(n)]
    for i in f.nodes:
        for j in f.nodes:
            if f.topology.capacity[i][j] <= 0:
                continue
            ticks = f.get_alpha_num_back(i, j)
            if f.get_link_type(i, j) != f.LinkType.SWITCH_GPU or f.user_input.instance.switch_to_gpu_link_on:
                ticks += 1 + f.get_beta_num_back(i, j)
            dist[i][j] = delay[i, j] = ticks
    for u in range(n):
        for i in range(n):
            for j in range(n):
                dist[i][j] = min(dist[i][j], dist[i][u] + dist[u][j])
    for side in (0, 1):
        crossing = [(i,j) for i,j in delay if i//8 == side and j//8 != side]
        if len(crossing) != 1:
            raise ValueError("Expected one directed bridge across this NDv2 cut")
        u,v = crossing[0]
        for s in f.nodes:
            if s//8 != side or s in f.topology.switch_indices:
                continue
            for c in f.chunks:
                # Expressions accumulate in fresh objects, avoiding repeated long
                # expression builds for destinations with the same latency.
                prefix = []
                for k in f.epochs:
                    current = gp.LinExpr(0.0) if not prefix else gp.LinExpr(prefix[-1])
                    current.add(f.flow[s][u][v][c][k])
                    prefix.append(current)
                for d in f.nodes:
                    if d//8 == side or not f.demand[s][d][c]:
                        continue
                    for k in f.epochs:
                        # A demand bit is measured at end of k. The corresponding
                        # next GPU buffer opens at k+1, including the final step's
                        # possibly stricter original terminal-delivery equation.
                        last = k + 1 - delay[u,v] - dist[v][d]
                        upper = 0 if last < 0 else prefix[min(last, f.num_epochs-1)]
                        f.model.addConstr(f.total_demand_sat[s][d][c][k] <= upper,
                                          name=f"ndv2_bridge_{s}_{d}_{c}_{k}")


def build_candidate(reference, destination, *, bridge_cuts=True):
    """Copy the supplied domain, applying substitutions only to native two-chassis NDv2."""
    payload = sources(Path(reference))
    for key, wanted in (("model.py", REFERENCE_MODEL), ("mapping.py", REFERENCE_MAPPING)):
        if hashlib.sha256(payload.get(key, "").encode()).hexdigest() != wanted:
            raise ValueError("Unrecognized native TE-CCL reference: " + key)
    if "solver.py" in payload or json.loads(payload.get("settings.json","{}")) != {}:
        raise ValueError("Expected the original solver and settings")
    model = payload["model.py"]
    def sub(old,new):
        nonlocal model
        if model.count(old)!=1:
            raise ValueError("Unexpected native model layout")
        model = model.replace(old,new)
    pred = "isinstance(self.topology, NDv2) and self.topology.chassis == 2"
    sub("            if self.demand[s][i][c]:\n                self.total_demand_sat",
        f"            if self.demand[s][i][c] and (not ({pred}) or k == self.num_epochs - 1):\n                self.total_demand_sat")
    anchor = "        logging.debug(f'Finished initializing buffer and demand_sat variables"
    sub(anchor, f"""        if {pred}:
            for s,i,c in product(self.nodes,self.nodes,self.chunks):
                if self.demand[s][i][c]:
                    for k in range(self.num_epochs-1):
                        self.total_demand_sat[s][i][c][k] = self.buffer[s][i][c][k+1]
""" + anchor)
    anchor = "            if k + 1 < self.num_epochs:\n                self.model.addConstr(self.total_demand_sat"
    sub(anchor, f"            if k + 1 < self.num_epochs:\n                if {pred}:\n                    continue\n                self.model.addConstr(self.total_demand_sat")
    anchor = "        if i not in self.topology.switch_indices:\n            self.aux_var.append"
    sub(anchor, f"""        if {pred} and i not in self.topology.switch_indices:
            for j in self.nodes:
                flow = self.flow[s][i][j][c][k]
                if isinstance(flow, Var):
                    self.model.addConstr(flow <= self.buffer[s][i][c][k], name=f'ndv2_gpu_edge_{{s}}_{{i}}_{{j}}_{{c}}_{{k}}')
        elif i not in self.topology.switch_indices:
            self.aux_var.append""")
    if bridge_cuts:
        anchor = "\ndef build_model(params):"
        sub(anchor, "\n" + inspect.getsource(add_ndv2_bridge_cuts) + "\n" + anchor)
        anchor = "    formulation.capacity_constraints()\n"
        sub(anchor, anchor + "    if isinstance(formulation.topology, NDv2) and formulation.topology.chassis == 2:\n        add_ndv2_bridge_cuts(formulation)\n")
    payload["model.py"] = model
    payload["mapping.py"] = inspect.getsource(map_ndv2_solution).replace("def map_ndv2_solution(", "def map_solution(",1)
    return _write_candidate(payload, destination)
