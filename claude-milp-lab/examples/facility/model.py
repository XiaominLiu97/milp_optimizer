"""Capacitated facility location; deliberately loose, but valid, linking bounds."""
import math

from pyscipopt import Model, quicksum


def build_model(params: dict) -> Model:
    demand = params["demand"]
    capacity = params["capacity"]
    fixed = params["fixed_cost"]
    costs = params["shipping_cost"]
    n, m = len(capacity), len(demand)
    if not n or not m or len(fixed) != n or len(costs) != n:
        raise ValueError("capacity/fixed_cost/shipping_cost dimensions disagree")
    if any(len(row) != m for row in costs):
        raise ValueError("shipping_cost must have one column per customer")
    scalars = demand + capacity + fixed + [v for row in costs for v in row]
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not math.isfinite(v) or v < 0 for v in scalars):
        raise ValueError("all numeric inputs must be finite and nonnegative")
    model = Model("facility_original")
    opened = [model.addVar(name=f"open_{i}", vtype="B") for i in range(n)]
    flow = [[model.addVar(name=f"ship_{i}_{j}", lb=0) for j in range(m)]
            for i in range(n)]
    for j in range(m):
        model.addCons(quicksum(flow[i][j] for i in range(n)) == demand[j],
                      name=f"demand_{j}")
    big_m = sum(demand)
    for i in range(n):
        outgoing = quicksum(flow[i][j] for j in range(m))
        model.addCons(outgoing <= capacity[i], name=f"capacity_{i}")
        model.addCons(outgoing <= big_m * opened[i], name=f"link_{i}")
    model.setObjective(quicksum(fixed[i] * opened[i] for i in range(n))
                       + quicksum(costs[i][j] * flow[i][j]
                                  for i in range(n) for j in range(m)), "minimize")
    return model
