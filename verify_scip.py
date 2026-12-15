"""Independent replay for GPU-only AllGather schedules and adapter regression checks."""
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from teccl import scip_backend as gp
from teccl.input_data import TopologyParams
from teccl.topologies.mesh import Mesh
from teccl.topologies.ndv2 import NDv2


def check_extremes():
    for maximum in (True, False):
        for minimize in (True, False):
            model = gp.Model('extreme_regression')
            model.scip.hideOutput()
            x = model.addVar(-10, 10, name='x')
            y = model.addVar(-10, 10, name='y')
            z = model.addVar(-10, 10, name='z')
            model.addConstr(x == -2)
            model.addConstr(y == 3)
            model.addConstr(z == (gp.max_ if maximum else gp.min_)([x, y, 0]))
            model.setObjective(z if minimize else -z)
            model.scip.optimize()
            assert model.Status == gp.GRB.OPTIMAL
            assert abs(z.x - (3 if maximum else -2)) < 1e-6

    for a in (0, 1):
        for b in (0, 1):
            for maximum in (True, False):
                model = gp.Model('binary_extreme_regression')
                model.scip.hideOutput()
                x = model.addVar(0, 1, vtype='B', name='x')
                y = model.addVar(0, 1, vtype='B', name='y')
                z = model.addVar(0, 1, name='z')
                model.addConstr(x == a)
                model.addConstr(y == b)
                model.addConstr(z == (gp.max_ if maximum else gp.min_)([x, y]))
                model.setObjective(-z if maximum else z)
                model.scip.optimize()
                assert abs(z.x - (max(a, b) if maximum else min(a, b))) < 1e-6


def replay(input_path):
    config = json.loads(Path(input_path).read_text())
    args = TopologyParams(**config['TopologyParams'])
    topology = {'Mesh': Mesh, 'NDv2': NDv2}[args.name](args)
    assert not topology.switch_indices, 'This replay checks GPU-only topologies'
    schedule_path = Path(config['InstanceParams']['schedule_output_file'])
    schedule = json.loads(schedule_path.read_text())
    dt = schedule['1-Epoch_Duration']
    count = config['InstanceParams']['num_chunks']
    nodes = len(topology.capacity)
    held = [{(i, c) for c in range(count)} for i in range(nodes)]
    arrivals = defaultdict(list)
    sends = defaultdict(list)
    loads = Counter()
    for line in schedule['7-Flows']:
        match = re.fullmatch(r'Chunk (\d+) from (\d+) traveled over (\d+)->(\d+) in epoch (\d+)', line)
        assert match, line
        c, s, i, j, k = map(int, match.groups())
        sends[k].append((s, i, j, c))
    last = 0
    for k in range(config['InstanceParams']['num_epochs'] + 1):
        for s, j, c in arrivals[k]:
            held[j].add((s, c))
        for s, i, j, c in sends[k]:
            assert (s, c) in held[i], ('send before arrival', s, i, j, c, k)
            cap = topology.capacity[i][j] * dt
            assert cap > 0
            beta = max(0, math.ceil(1 / cap) - 1)
            ratio = topology.alpha[i][j] / dt
            alpha = math.ceil(ratio) if ratio > config['InstanceParams'].get('alpha_threshold', 0.1) else 0
            arrival = k + beta + alpha + 1
            arrivals[arrival].append((s, j, c))
            last = max(last, arrival)
            for t in range(k, k + beta + 1):
                loads[i, j, t] += 1
        for (i, j, t), load in loads.items():
            cap = topology.capacity[i][j] * dt
            beta = max(0, math.ceil(1 / cap) - 1)
            assert load <= (beta + 1) * cap + 1e-6, ('capacity exceeded', i, j, t)
    expected = {(s, c) for s in range(nodes) for c in range(count)}
    assert all(chunks == expected for chunks in held), 'Unmet AllGather demand'
    assert last == schedule['3-Epochs_Required']
    result = {'valid': True, 'demands_checked': nodes * (nodes - 1) * count,
              'transmissions': sum(map(len, sends.values())), 'completion_epochs': last}
    schedule_path.with_name('replay_validation.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    import sys
    check_extremes()
    print('Twelve min/max regression cases passed')
    for filename in sys.argv[1:]:
        print(filename, replay(filename))
