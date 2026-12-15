"""Generate expert AllGather demonstrations with the local TE-CCL SCIP port."""
import argparse
import hashlib
import json
import random
import time
from pathlib import Path

import numpy as np
from teccl.input_data import GurobiParams, InstanceParams, TopologyParams, UserInputParams
from teccl.scip_backend import LinExpr
from teccl.solvers.allgather import AllGatherFormulation
from teccl.topologies.mesh import Mesh
from teccl.topologies.dgx1 import DGX1
from teccl.topologies.topology import Topology

from simulator import Network, replay, rollout


class GraphTopology(Topology):
    def __init__(self, params, net):
        self.net = net
        super().__init__(params)

    def construct_topology(self, params):
        self.node_per_chassis = self.net.n
        dt = self.net.spec["epoch_seconds"]
        self.capacity = (self.net.cap / dt).tolist()
        # Put alpha inside the desired ceil interval, away from floating-point boundaries.
        self.alpha = np.where(self.net.cap, np.maximum(0, self.net.delay - 1.5) * dt, -1).tolist()

    def set_switch_indicies(self):
        self.switch_indices = []


def benchmark(name, chunks):
    params = TopologyParams(name=name, side_length=2, chunk_size=0.0625)
    topo = {"Mesh": Mesh, "DGX1": DGX1}[name](params)
    dt = topo.epoch_duration_slow_link
    links = [[i, j, round(rate * dt), 1] for i, row in enumerate(topo.capacity)
             for j, rate in enumerate(row) if rate]
    return dict(name=name, nodes=len(topo.capacity), chunks=chunks, links=links, epoch_seconds=dt)


def synthetic(rng, sizes):
    n = rng.choice(sizes)
    pairs = set()
    # Random spanning tree plus shortcuts, with bidirectional physical links.
    for i in range(1, n):
        pairs.add((rng.randrange(i), i))
    p = rng.uniform(.12, .55)
    links = []
    for i in range(n):
        for j in range(i + 1, n):
            if (i, j) in pairs or rng.random() < p:
                cap = 1 + int(rng.random() < .28)
                delay = 1 + int(rng.random() < .22)
                links.extend([[i, j, cap, delay], [j, i, cap, delay]])
    return dict(name="Synthetic", nodes=n, chunks=rng.choice([1, 2]),
                links=links, epoch_seconds=0.000625)


def fingerprint(spec):
    # Weighted color refinement is invariant to node IDs. Collisions only
    # discard additional graphs. Ignore chunk count for split isolation.
    labels = [""] * spec["nodes"]
    for _ in labels:
        neighbors = [[] for _ in labels]
        for i, j, cap, delay in spec["links"]:
            neighbors[i].append((cap, delay, labels[j]))
        labels = [hashlib.sha256(repr((old, sorted(row))).encode()).hexdigest()
                  for old, row in zip(labels, neighbors)]
    return hashlib.sha256("".join(sorted(labels)).encode()).hexdigest()


class Feasibility(AllGatherFormulation):
    """Same feasible set, no secondary preference for earlier deliveries."""
    def objective_formulation(self, objective_type):
        return LinExpr(0.)


def formulation(net, horizon, seconds, feasibility=False):
    spec = net.spec
    params = UserInputParams()
    params.topology = TopologyParams(name=spec["name"], side_length=2, chunk_size=.0625)
    params.gurobi = GurobiParams(time_limit=seconds / 3600, mip_gap=0, output_flag=0,
                                feasibility_tol=1e-6, intfeas_tol=1e-6)
    if spec["name"] in ("Mesh", "DGX1"):
        topo = {"Mesh": Mesh, "DGX1": DGX1}[spec["name"]](params.topology)
    else:
        topo = GraphTopology(params.topology, net)
    params.instance = InstanceParams(num_chunks=net.chunks, num_epochs=horizon,
                                     epoch_duration=spec["epoch_seconds"])
    model = (Feasibility if feasibility else AllGatherFormulation)(params, topo)
    if not np.allclose(np.array(topo.capacity) * model.epoch_duration, net.cap):
        raise ValueError("Capacity mismatch")
    for i, j, _, delay in spec["links"]:
        if 1 + model.get_alpha_num_back(i, j) + model.get_beta_num_back(i, j) != delay:
            raise ValueError("Delay mismatch")
    return model


def solve(spec, seconds, feasibility=False):
    start = time.perf_counter()
    net = Network(spec)
    upper = len(rollout(net))
    attempts = []
    for horizon in range(net.lower, upper + 1):
        model = formulation(net, horizon, seconds, feasibility)
        model.encode_problem()
        scip = model.model.scip
        status = str(scip.getStatus())
        attempts.append(dict(horizon=horizon, status=status, seconds=scip.getSolvingTime()))
        if status == "infeasible":
            continue
        sol = scip.getBestSol()
        if sol is None:
            return dict(spec=spec, attempts=attempts, rejected="unresolved horizon")
        if not scip.checkSol(sol, completely=True, original=True):
            raise ValueError("SCIP original constraint check failed")
        flows, _, _, last = model.get_flows_buffer_demand()
        schedule = [[] for _ in range(last + 1)]
        for s, i, j, c, t in sorted(flows):
            schedule[t].append([s, i, j, c])
        replay(net, schedule)
        if last + 1 != horizon:
            raise ValueError("Inconsistent minimal horizon")
        return dict(spec=spec, lower=net.lower, attempts=attempts, schedule=schedule,
                    makespan_optimal=True, paper_optimal=not feasibility and status == "optimal",
                    expert_seconds=time.perf_counter() - start)
    raise RuntimeError("SCIP rejected even the feasible greedy horizon")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("data"))
    parser.add_argument("--counts", type=int, nargs=3, default=[160, 32, 48])
    parser.add_argument("--sizes", type=int, nargs="+", default=[4, 5, 6, 7])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seconds", type=float, default=3, help="per SCIP horizon")
    args = parser.parse_args()
    if min(args.counts) < 1 or min(args.sizes) < 2 or args.seconds <= 0:
        parser.error("Invalid counts, sizes or time limit")
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "config.json").write_text(json.dumps(vars(args), default=str, indent=2))
    rng = random.Random(args.seed)
    benchmarks = [benchmark(name, c) for name in ("Mesh", "DGX1") for c in (1, 2)]
    seen = {fingerprint(spec) for spec in benchmarks}
    with (args.out / "rejected.jsonl").open("w") as failures:
        for split, count in zip(["train", "val", "test", "benchmark"], [*args.counts, len(benchmarks)]):
            accepted = 0
            with (args.out / (split + ".jsonl")).open("w") as output:
                for trial in range(count if split == "benchmark" else 100 * count):
                    if split == "benchmark":
                        spec = benchmarks[trial]
                    else:
                        spec = synthetic(rng, args.sizes)
                        if fingerprint(spec) in seen:
                            continue
                    key = fingerprint(spec)
                    seen.add(key)
                    row = solve(spec, args.seconds)
                    row.update(graph=key, split=split)
                    if "rejected" in row:
                        print(json.dumps(row), file=failures, flush=True)
                        continue
                    print(json.dumps(row), file=output, flush=True)
                    accepted += 1
                    if accepted % 20 == 0 or accepted == count:
                        print(split, accepted, "/", count, flush=True)
                    if accepted == count:
                        break
            if accepted != count:
                raise RuntimeError(f"Only {accepted}/{count} {split} graphs. Increase sizes or seconds.")
    (args.out / "COMPLETE").touch()


if __name__ == "__main__":
    main()
