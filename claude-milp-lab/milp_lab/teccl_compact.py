"""Generate a standalone compact candidate for the pinned TECCL Mesh model.

The reference stays immutable. Both substitutions follow equalities in its
original formulation. Other topology types retain the original MILP.
"""
import hashlib
import inspect
from pathlib import Path
from .storage import sources, _write_candidate

REFERENCE_MODEL = "22b2e936936e04057b919dbec4cf8895363572ef6c498cff5497f6d87659a4d4"


def map_compact_solution(params, values):
    result = dict(values)
    if params["TopologyParams"]["name"] != "Mesh":
        return result
    # Each GPU/source/chunk/epoch has a buffer and an outgoing maximum in the
    # reference, including positions where the model has no active outgoing arc.
    maxima = {k[len("buffer_"):]: 0.0 for k in values if k.startswith("buffer_")}
    for key, value in values.items():
        if key.startswith("flow_"):
            s, i, j, c, k = key[len("flow_"):].split("_")
            slot = "_".join((s,i,c,k))
            maxima[slot] = max(maxima[slot], value)
        elif key.startswith("total_demand_"):
            s, i, c, terminal = key[len("total_demand_"):].split("_")
            for k in range(int(terminal)):
                result[f"total_demand_{s}_{i}_{c}_{k}"] = values[f"buffer_{s}_{i}_{c}_{k+1}"]
    result.update({"aux_var_" + slot: value for slot, value in maxima.items()})
    return result


def build_candidate(reference, destination):
    payload = sources(Path(reference))
    model = payload["model.py"]
    if hashlib.sha256(model.encode()).hexdigest() != REFERENCE_MODEL:
        raise ValueError("Unrecognized TECCL reference model. Review the substitutions before using it.")
    if payload.get("mapping.py", "").strip() != "def map_solution(params, values):\n    return dict(values)":
        raise ValueError("Expected the original identity mapping")
    def replace(old, new):
        nonlocal model
        if model.count(old) != 1:
            raise ValueError("Unexpected TECCL model layout")
        model = model.replace(old, new)
    replace("            if self.demand[s][i][c]:\n                self.total_demand_sat",
            "            if self.demand[s][i][c] and (not isinstance(self.topology, Mesh) or k == self.num_epochs-1):\n                self.total_demand_sat")
    anchor = "        logging.debug(f'Finished initializing buffer and demand_sat variables"
    replace(anchor, """        if isinstance(self.topology, Mesh):
            for s, i, c in product(self.nodes, self.nodes, self.chunks):
                if self.demand[s][i][c]:
                    for k in range(self.num_epochs-1):
                        self.total_demand_sat[s][i][c][k] = self.buffer[s][i][c][k+1]
""" + anchor)
    anchor = "            if k + 1 < self.num_epochs:\n                self.model.addConstr(self.total_demand_sat"
    replace(anchor, "            if k + 1 < self.num_epochs:\n                if isinstance(self.topology, Mesh):\n                    continue\n                self.model.addConstr(self.total_demand_sat")
    anchor = "        if i not in self.topology.switch_indices:\n            self.aux_var.append"
    replace(anchor, """        if isinstance(self.topology, Mesh):
            for j in self.nodes:
                flow = self.flow[s][i][j][c][k]
                if isinstance(flow, Var):
                    self.model.addConstr(flow <= self.buffer[s][i][c][k], name=f'node_edge_{s}_{i}_{j}_{c}_{k}')
        elif i not in self.topology.switch_indices:
            self.aux_var.append""")
    payload["model.py"] = model
    payload["mapping.py"] = inspect.getsource(map_compact_solution).replace("def map_compact_solution(", "def map_solution(", 1)
    return _write_candidate(payload, destination)
