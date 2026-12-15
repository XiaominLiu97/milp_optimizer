def map_solution(params, values):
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
