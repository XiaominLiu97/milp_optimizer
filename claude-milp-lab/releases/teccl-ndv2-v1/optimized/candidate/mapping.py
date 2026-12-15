def map_solution(params, values):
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
