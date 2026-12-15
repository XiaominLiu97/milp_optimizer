"""Serial benchmarks avoid CPU contention between compared solvers."""
import json
from pathlib import Path
import subprocess
import sys

root = Path('results/exact_perf')
jobs = []
for seed in (1, 2):
    for baseline in (True, False):
        jobs.append((f'{"baseline" if baseline else "final"}{seed}',
                     ['--seed', str(seed)] + (['--baseline'] if baseline else [])))
for baseline in (False, True):
    jobs.append((f'exact11_{"baseline" if baseline else "final"}',
                 ['--input', str(root/'ndv2_exact11.json')] + (['--baseline'] if baseline else [])))
for name, args in jobs:
    with (root / f'{name}.log').open('w') as log:
        subprocess.run([sys.executable, 'benchmark_exact.py', '--output', str(root/f'{name}.json'), *args],
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    result = json.loads((root/f'{name}.json').read_text())
    print(name, result['wall_seconds'], result['solve_seconds'], [r['status'] for r in result['rows']], flush=True)
