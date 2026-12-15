"""SCIP log diagnostics and version-aware curated parameter metadata."""
import csv
import math
from pathlib import Path

from .logs import parse_scip_log
from .est_time import predict_time


def clean(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def parameter_catalog(model, directory):
    """Use upstream search domains, actual installed defaults and SCIP comments."""
    path = Path(directory) / 'ldst-parameters.set'
    model.writeParams(str(path), comments=True, onlychanged=False)
    comments, descriptions = [], {}
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        if line.startswith('#'):
            comments.append(line.lstrip('# ').strip())
        elif '=' in line:
            descriptions[line.split('=', 1)[0].strip()] = ' '.join(comments)[-1800:]
            comments = []
        elif not line.strip():
            comments = []
    actual = model.getParams()
    catalog = {}
    with Path(__file__).with_name('whitelist_curated_typed.csv').open() as handle:
        for item in csv.DictReader(handle):
            name = item['name']
            if name not in actual:
                continue
            entry = {'type': item['type'], 'default': actual[name],
                     'description': descriptions.get(name, name)}
            for key in ('lower', 'upper'):
                if item[key]:
                    entry[key] = float(item[key])
            if item['type'] == 'cat':
                entry['choices'] = item['choices'].split('|')
            catalog[name] = entry
    return catalog


def diagnostics(path, result, time_limit):
    parsed = parse_scip_log(Path(path))
    info = parsed['info']
    # Use full-precision API values for the estimator's summary fields.
    info.update(status=result['status'], solving_time=result['solve_time'],
                primal_bound=result['primal_bound'], dual_bound=result['dual_bound'])
    estimate, details = predict_time(parsed, trunc_time=time_limit, return_details=True, warn=False)
    for group in ('separators', 'heuristics', 'cutselectors'):
        if isinstance(info.get(group), dict):
            active = [(name, values) for name, values in info[group].items()
                      if any(isinstance(v, (int, float)) and math.isfinite(v) and v > 0 for v in values.values())]
            active.sort(key=lambda item: item[1].get('exectime') or 0, reverse=True)
            info[group] = dict(active[:12])
    columns, rows = parsed['columns'], parsed['rows']
    # Retain uniformly spaced trajectory snapshots, including both endpoints.
    indices = sorted({round(i * (len(rows) - 1) / 31) for i in range(32)}) if rows else []
    return clean({'info': info, 'columns': columns, 'trajectory': [rows[i] for i in indices],
                  'progress_rows': len(rows), 'completion_time': estimate,
                  'completion_estimate': {k: v for k, v in details.items() if k != 'samples_used'},
                  'primal_dual_integral': info.get('primal_dual_integral')})
