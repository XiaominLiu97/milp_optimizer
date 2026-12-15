"""Log-Driven Semantic Tuning: sparse validated edits around the measured best."""
import json
import math
from pathlib import Path

from .agents import validate_result, redact
from .storage import copy_candidate, write_json
from .worker import validate_settings

DEFAULTS = {'trials': 10, 'max_edits': 5}
INSTRUCTIONS = (
    'Use Log-Driven Semantic Tuning (LDST). Read ldst.current_best diagnostics and '
    'the typed parameter catalog with SCIP semantics. Diagnose presolve, root LP, '
    'cuts, branching, heuristics and bound progress using actual logs; do not invent '
    'missing metrics. Propose a sparse JSON dictionary of parameter edits relative '
    'to current_best.settings, in settings.json only (not a full replacement). '
    'Use at most ldst.config.max_edits changed keys from ldst.parameter_catalog. '
    'Explain each edit via observed behavior, expected effect and regression risk. '
    'Use the archive and validation feedback to avoid duplicate configurations. '
    'The controller merges edits, validates and evaluates them. No solver.py, '
    'model changes, budget/seed/tolerance changes, or cut/branch code generation. '
    'Loss is a training search signal; estimated completion time is not measured speedup.'
)


def validate_config(value=None):
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError('Unknown LDST configuration fields')
    result = {**DEFAULTS, **value}
    for key, maximum in [('trials', 50), ('max_edits', 10)]:
        if type(result[key]) is not int or not 1 <= result[key] <= maximum:
            raise ValueError(f'LDST {key} must be 1..{maximum}')
    return result


def merge_edits(current, edits, catalog, max_edits):
    validate_settings(edits)
    changed = 0
    for key, value in edits.items():
        if key not in catalog:
            raise ValueError(f'Parameter outside installed LDST whitelist: {key}')
        meta = catalog[key]
        kind = meta['type']
        valid = ((kind == 'bool' and type(value) is bool)
                 or (kind == 'int' and type(value) is int)
                 or (kind == 'float' and type(value) in (int, float) and math.isfinite(value))
                 or (kind == 'cat' and type(value) is str and value in meta['choices']))
        if not valid or (kind in ('int', 'float') and not meta['lower'] <= value <= meta['upper']):
            raise ValueError(f'Invalid typed parameter value: {key}')
        changed += value != current.get(key, meta['default'])
    if not 1 <= changed <= max_edits:
        raise ValueError(f'LDST requires 1..{max_edits} effective edits')
    return {**current, **edits}


def signature(settings, catalog):
    # Explicit defaults and absent defaults represent the same configuration.
    return json.dumps({**{k: v['default'] for k, v in catalog.items()}, **settings}, sort_keys=True)


def regime(row):
    if row.get('status') == 'optimal' and row.get('feasible'):
        return 'completion_time'
    if row.get('feasible'):
        return 'primal_dual_integral'
    return 'dual_bound'


def loss(rows, baseline):
    if not rows or len(rows) != len(baseline):
        raise ValueError('Missing paired training measurements')
    terms = []
    for before, after in zip(baseline, rows):
        if (before.get('instance_id'), before.get('seed')) != (after.get('instance_id'), after.get('seed')):
            raise ValueError('Unpaired training measurements')
        for row in (before, after):
            if row.get('split', 'train') != 'train' or row.get('error') or row.get('verification_errors'):
                raise ValueError('Invalid training evidence')
        if after.get('status') not in {'optimal', 'timelimit', 'gaplimit'}:
            raise ValueError('Unsupported candidate solve status')
        if after.get('objective') is not None and not after.get('feasible'):
            raise ValueError('Incumbent failed original-model verification')
        if before.get('objective_sense') != after.get('objective_sense'):
            raise ValueError('Objective sense changed')
        if before.get('status') == after.get('status') == 'optimal' and not math.isclose(
                before['objective'], after['objective'], rel_tol=1e-6, abs_tol=1e-6):
            raise ValueError('Reference optimum changed')
        mode = regime(before)
        if mode == 'dual_bound':
            b, c = before.get('dual_bound'), after.get('dual_bound')
            if any(type(v) not in (int, float) or not math.isfinite(v) for v in (b, c)):
                raise ValueError('Missing finite dual bounds')
            direction = -1 if before['objective_sense'] == 'minimize' else 1
            term = 1 + direction * (c - b) / (abs(b) + 1e-6)
        else:
            b = before.get('ldst_diagnostics', {}).get(mode)
            c = after.get('ldst_diagnostics', {}).get(mode)
            if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in (b, c)):
                raise ValueError(f'Missing finite {mode}; cannot invent tuning loss')
            term = max(c, 1e-6) / max(b, 1e-6)
        terms.append(max(term, 1e-6))
    return math.exp(sum(math.log(t) for t in terms) / len(terms))


def tune_solver(*, node, context, parent, workdir, ask, benchmark, emit, config=None):
    config = validate_config(config)
    workdir, parent = Path(workdir), Path(parent)
    workdir.mkdir(parents=True, exist_ok=True)
    original = json.loads((parent / 'settings.json').read_text()) if (parent / 'settings.json').exists() else {}
    # Always obtain a baseline for this exact parent; never import validation history.
    baseline = benchmark(parent, workdir.name + '-ldst-baseline')
    catalogs = [r.get('ldst_parameter_catalog', {}) for r in baseline]
    catalog = {k: v for k, v in (catalogs[0] if catalogs else {}).items()
               if all(c.get(k) == v for c in catalogs)}
    if not catalog:
        raise ValueError('LDST requires installed SCIP parameter metadata')
    loss(baseline, baseline)  # Fail closed on missing diagnostic evidence.
    def brief(rows):
        keys = ('instance_id', 'seed', 'status', 'feasible', 'objective', 'objective_sense',
                'solve_time', 'process_wall_time', 'gap', 'dual_bound', 'ldst_diagnostics')
        return [{k: row[k] for k in keys if k in row} for row in rows[:32]]
    best = {'name': 'parent', 'loss': 1.0, 'settings': original, 'measurements': brief(baseline)}
    archive, seen = [], {signature(original, catalog)}
    trace = {'method': 'LDST', 'node_id': node['id'], 'name': workdir.name, 'config': config,
             'status': 'running', 'state': 'asking', 'events': archive, 'selected': 'parent',
             'regimes': [{'instance_id': r.get('instance_id'), 'seed': r.get('seed'), 'regime': regime(r)} for r in baseline],
             'counts': {'agent_calls': 0, 'benchmarks': 1, 'duplicates': 0},
             'limits': {'agent_calls': config['trials'], 'benchmarks': config['trials'] + 1}}
    def persist():
        trace['best_loss'] = best['loss']
        write_json(workdir / 'ldst.json', trace)
    persist()
    for trial in range(1, config['trials'] + 1):
        name = f'{workdir.name}-ldst-{trial}'
        event = {'name': name, 'trial': trial, 'parent': best['name'], 'status': 'failed'}
        trace.update(state='asking', current_candidate=name)
        trace['counts']['agent_calls'] += 1
        persist()
        emit('ldst_trial', name=name, node_id=node['id'], trial=trial)
        try:
            payload = {k: context[k] for k in ('sources', 'original_sources', 'objective') if k in context}
            payload['ldst'] = {'config': config, 'parameter_catalog': catalog, 'current_best': best,
                               'archive': [{k: v for k, v in e.items() if k != 'measurements'} for e in archive[-10:]],
                               'regimes': trace['regimes'], 'diagnostic_row_limit': 32, 'instructions': INSTRUCTIONS}
            response = ask(json.loads(json.dumps(payload)), name)
            validate_result(response, role='tuning')
            event['summary'] = redact(response['summary'])[:2000]
            if not response['approve'] or not response['files']:
                event['status'] = 'no_change' if response['approve'] else 'rejected'
            else:
                files = response['files']
                if len(files) != 1 or files[0]['path'] != 'settings.json' or 'content' not in files[0]:
                    raise ValueError('LDST requires one settings.json edit dictionary')
                edits = json.loads(files[0]['content'])
                settings = merge_edits(best['settings'], edits, catalog, config['max_edits'])
                key = signature(settings, catalog)
                event['edits'] = edits
                if key in seen:
                    event['status'] = 'duplicate'
                    trace['counts']['duplicates'] += 1
                else:
                    seen.add(key)
                    candidate = copy_candidate(parent, workdir / 'candidates' / name)
                    write_json(candidate / 'settings.json', settings)
                    trace['state'] = 'benchmarking'
                    trace['counts']['benchmarks'] += 1
                    persist()
                    rows = benchmark(candidate, name)
                    score = loss(rows, baseline)
                    event.update(status='measured', loss=score, measurements=brief(rows))
                    if score < best['loss']:
                        best = {'name': name, 'loss': score, 'settings': settings, 'measurements': brief(rows)}
                        trace['selected'] = name
        except Exception as exc:
            event['error'] = redact(f'{type(exc).__name__}: {exc}')[:2000]
        archive.append(event)
        persist()
        emit('ldst_result', name=name, node_id=node['id'], status=event['status'], loss=event.get('loss'), error=event.get('error'))
        if event['status'] == 'no_change':
            trace['stop_reason'] = 'agent_no_change'
            break
    trace.update(status='completed', state='completed')
    persist()
    return {'summary': f"LDST selected {best['name']}; normalized training loss {best['loss']:.6g} (not measured speedup).",
            'files': [{'path': 'settings.json', 'content': json.dumps(best['settings'], indent=2)}] if best['name'] != 'parent' else [],
            'assumptions': ['Regimes and normalization fixed from paired parent training runs; outer gates remain required.'],
            'risks': ['Native SCIP adaptation; completion estimates are search signals, not proofs or measured speedups.'], 'approve': True}
