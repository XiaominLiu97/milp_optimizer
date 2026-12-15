"""Compare archived upstream schedules; prove the fixed-epoch NDv2 bound.

The added objective bound is derived from the directed chassis cut and
post-crossing propagation. It is NOT inferred from an incumbent solution.
The original time-limited solve metadata is left unchanged.
"""
import json
import math
import re
from pathlib import Path
from pyscipopt import Model
from teccl.input_data import TopologyParams
from teccl.topologies.ndv2 import NDv2
from verify_scip import replay

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'results' / 'github_comparison'
OUT.mkdir(exist_ok=True)
EXPECTED = {(s, d, 0) for s in range(16) for d in range(16) if s != d}


def inspect(path):
    data = json.loads(path.read_text())
    demands = set()
    for name in data['8-Chunk paths']:
        match = re.fullmatch(r'Demand at (\d+) for chunk (\d+) from (\d+) met by epoch (\d+)', name)
        assert match, name
        d, c, s, _ = map(int, match.groups())
        demands.add((s, d, c))
    return dict(path=str(path.relative_to(ROOT)), epoch_ms=data['1-Epoch_Duration'] * 1000,
                epochs=data['3-Epochs_Required'], finish_ms=data['4-Collective_Finish_Time'] * 1000,
                bandwidth_GBps=data['5-Algo_Bandwidth'], demand_count=len(demands),
                missing_demands=sorted(EXPECTED-demands), unexpected_demands=sorted(demands-EXPECTED),
                gpu_zero_as_switch=any('via switches 0' in s for s in data['7-Flows']))


def derive_bound(topology, dt):
    assert not topology.switch_indices
    # This proof applies to one indivisible chunk per GPU, zero modeled alpha,
    # two equal chassis, and exactly one directed edge across each cut.
    for i in range(16):
        for j in range(16):
            if topology.capacity[i][j] > 0:
                assert topology.alpha[i][j] / dt <= 0.1
    bounds = []
    for source_nodes, destination_nodes in [(list(range(8)), list(range(8, 16))),
                                            (list(range(8, 16)), list(range(8)))]:
        cut = [(i, j) for i in source_nodes for j in destination_nodes if topology.capacity[i][j] > 0]
        assert len(cut) == 1
        u, v = cut[0]
        service = 1 / (topology.capacity[u][v] * dt)
        assert math.isclose(service, round(service))
        # Each of the eight distinct chunks must cross at least once. The
        # last first-arrival across this single edge occurs no earlier than
        # 8 * service epochs, even if all chunks were ready at the sender.
        cut_bound = len(source_nodes) * round(service)
        dist = {(i, j): (0 if i == j else math.ceil(1 / (topology.capacity[i][j] * dt))
                         if topology.capacity[i][j] > 0 else math.inf)
                for i in destination_nodes for j in destination_nodes}
        for k in destination_nodes:
            for i in destination_nodes:
                for j in destination_nodes:
                    dist[i, j] = min(dist[i, j], dist[i, k] + dist[k, j])
        # All remote GPUs need that last chunk. Exiting and re-entering the
        # chassis cannot shortcut this path: the only ingress is v itself.
        tail = max(dist[v, j] for j in destination_nodes)
        farthest = [j for j in destination_nodes if dist[v, j] == tail]
        bounds.append(dict(cross_edge=[u, v], distinct_chunks=8,
                           epochs_per_chunk=round(service), cut_epochs=cut_bound,
                           farthest_nodes=farthest, downstream_epochs=tail,
                           lower_bound_epochs=cut_bound + tail))
    return dict(epoch_ms=dt*1000, directions=bounds,
                lower_bound_epochs=max(b['lower_bound_epochs'] for b in bounds))


def main():
    github = {}
    base = ROOT / 'teccl/examples/experiments/output_provided/NDv2_output/2_chassis/AllGather'
    for variant in ['Slow', 'Fast', 'Fast_Early_Stop']:
        github[variant] = inspect(base / variant / '1GB.json')
        assert len(github[variant]['missing_demands']) == 30
        assert all(s == 0 or d == 0 for s, d, c in github[variant]['missing_demands'])
    candidate = inspect(ROOT / 'results/ndv2_allgather/schedule.json')
    assert candidate['demand_count'] == 240 and not candidate['missing_demands']
    replay_result = replay(ROOT / 'scip_inputs/ndv2_allgather.json')
    topo = NDv2(TopologyParams(name='NDv2', chassis=2, chunk_size=0.0625))
    slow_bound = derive_bound(topo, 0.005)
    fast_bound = derive_bound(topo, 0.00125)
    assert slow_bound['lower_bound_epochs'] == candidate['epochs'] == 10

    # Confirm the incumbent meets a mathematically justified lower bound in
    # SCIP as well. This is a NEW solve with a redundant valid inequality;
    # the initial 120-second run itself still has status timelimit.
    model = Model('NDv2_with_proven_cut_bound')
    model.hideOutput()
    model.readProblem(str(ROOT / 'results/ndv2_allgather/model_001.cip'))
    model.addCons(model.getObjective() >= slow_bound['lower_bound_epochs'], name='proven_chassis_cut_and_tail_bound')
    model.readSol(str(ROOT / 'results/ndv2_allgather/model_001.sol'))
    model.setRealParam('limits/time', 60.0)
    model.setRealParam('limits/gap', 0.0)
    model.optimize()
    certificate = dict(status=str(model.getStatus()), objective=model.getObjVal(),
                       dual_bound=model.getDualbound(), gap=model.getGap(),
                       solve_seconds=model.getSolvingTime(),
                       solution_valid=model.checkSol(model.getBestSol(), completely=True, original=True),
                       note='New solve with independently proved redundant objective lower bound of 10.')
    assert certificate['status'] == 'optimal' and certificate['objective'] == 10
    report = dict(github=github, scip=candidate, replay=replay_result,
                  slow_epoch_proof=slow_bound, fast_epoch_lower_bound_only=fast_bound,
                  scip_with_proven_bound=certificate)
    (OUT / 'audit.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(slow_bound=slow_bound, fast_bound=fast_bound, certificate=certificate), indent=2))


if __name__ == '__main__':
    raise SystemExit('Superseded audit: GPU 0 must remain an upstream switch. See README_SCIP.md and results/ndv2_upstream_slow.')
