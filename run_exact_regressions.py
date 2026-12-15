"""Serial integration checks on additional topology/objective configurations."""
import json
from pathlib import Path
import subprocess
import sys

root = Path('results/exact_perf')
if len(sys.argv) == 1:
    subprocess.run([sys.executable, 'test_exact_formulation.py'], check=True)
cases = {'mesh_alltoall': 'scip_inputs/mesh_alltoall.json',
         'dgx1': 'results/topology_bench/dgx1_ag.input.json',
         'dgx2': 'results/topology_bench/dgx2_h5.input.json'}
for name, config in cases.items():
    if len(sys.argv) > 1 and name != sys.argv[1]:
        continue
    # Compare fixed-horizon optimal objectives; iterative feasibility search
    # legitimately returns different first incumbents with the same makespan.
    data = json.loads(Path(config).read_text())
    data['InstanceParams']['solution_method'] = 1
    data['GurobiParams']['mip_gap'] = 0
    config = str(root/f'{name}_exact.input.json')
    Path(config).write_text(json.dumps(data))
    results = []
    for baseline in (True, False):
        label = f'{name}_{"baseline" if baseline else "final"}'
        with (root/f'{label}.log').open('w') as log:
            subprocess.run([sys.executable, 'benchmark_exact.py', '--input', config, '--output', str(root/f'{label}.json'),
                            *(['--baseline'] if baseline else [])], stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=180)
        results.append(json.loads((root/f'{label}.json').read_text()))
    assert [r['status'] for r in results[0]['rows']] == [r['status'] for r in results[1]['rows']]
    assert all(r['status'] == 'optimal' for result in results for r in result['rows'])
    assert abs(results[0]['rows'][-1]['objective']-results[1]['rows'][-1]['objective']) < 1e-6
    print(name, 'PASS', [(r['wall_seconds'], r['solve_seconds']) for r in results], flush=True)
