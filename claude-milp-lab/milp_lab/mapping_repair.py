"""Narrow, deterministic repair of an ambiguous split in generated solution mappings."""
import ast
import re


def repair_with_agent(candidate, name, context, ask, benchmark, reference_rows, *, attempts=1, on_attempt=None, review=None):
    """Bounded training-only repairs; model and evaluation policy are immutable.

    ask receives candidate sources and original validation errors. All proposals
    stay archived; only a mapping-only patch passing original checks is adopted.
    """
    from .storage import apply_proposal, sources, fingerprint
    from .orchestrator import usable_evolution_parent, agent_metrics
    if type(attempts) is not int or not 1 <= attempts <= 3:
        raise ValueError('Mapping repair budget must be 1..3')
    current, failures = candidate, context['measurements']
    rejected_patch = None
    independent_review = context.get('diagnostic',{}).get('independent_review')
    seen = {fingerprint(candidate).get('mapping.py')}
    for index in range(1, attempts + 1):
        label = name + '.mapping-agent-repair' + (f'-{index}' if index > 1 else '')
        payload = {**context, 'sources':sources(current), 'measurements':failures,
               'diagnostic':{**context.get('diagnostic',{}), 'phase':'mapping_only_repair',
                   'repair_attempt':index, 'repair_budget':attempts,
                   'instruction':'Restore original auxiliary values from solved physical variables. '
                     'For max-outflow auxiliaries use max of actual outgoing flows, including copying switches. '
                     'Incoming sums and absent _alpha/_beta metadata do not define a max-outflow auxiliary. '
                     'Topology must come from original input semantics, not inferred incumbent values.',
                   'training_failures':failures, 'rejected_patch':rejected_patch,
                   'independent_review':independent_review}}
        proposal = ask(payload, label)
        if not proposal.get('approve') or not proposal.get('files'):
            return None
        if any(item.get('path') != 'mapping.py' for item in proposal['files']):
            raise ValueError('Mapping-only repair attempted to edit another file')
        try:
            repaired = apply_proposal(current, candidate.parent/label,
                                  'formulation',proposal)
        except SyntaxError as exc:
            failures = [{'error':f'SyntaxError: {exc.msg} at line {exc.lineno}', 'status':'error','feasible':False}]
            rejected_patch = proposal['files']
            if on_attempt:
                on_attempt(dict(attempt=label, repair_attempt=index, passed_training_checks=False, errors=failures))
            continue
        rejected_patch = None
        digest = fingerprint(repaired).get('mapping.py')
        if digest in seen:
            if on_attempt:
                on_attempt(dict(attempt=label, repair_attempt=index, passed_training_checks=False, reason='Repeated mapping; stopped'))
            return None
        seen.add(digest)
        rows = benchmark(repaired,label)
        passed = usable_evolution_parent(rows,reference_rows)
        independent_review = review(repaired,label,rows,proposal) if passed and review else None
        accepted = passed and (independent_review is None or independent_review.get('approve') is True)
        failures = agent_metrics(rows)
        if on_attempt:
            on_attempt(dict(attempt=label, repair_attempt=index, passed_training_checks=passed,
                            accepted=accepted, review=independent_review,
                            errors=[{k:r[k] for k in ('instance_id','error','verification_errors') if k in r}
                                    for r in rows if r.get('error') or r.get('verification_errors')]))
        if accepted:
            return repaired, rows, proposal
        current = repaired
    return None


def training_mapping_contract(rows):
    """Compact observed name/index evidence; never incumbent values or holdouts."""
    result = []
    for row in rows:
        groups = {}
        for name in row.get('solution', {}):
            match = re.fullmatch(r'(buffer|flow|aux_var)((?:_\d+)+)', name)
            if not match:
                continue
            prefix, suffix = match.groups()
            indices = list(map(int, suffix[1:].split('_')))
            group = groups.setdefault(prefix, {'count':0,'index_ranges':[[i,i] for i in indices],'examples':[]})
            group['count'] += 1
            for bounds, index in zip(group['index_ranges'],indices):
                bounds[0],bounds[1] = min(bounds[0],index),max(bounds[1],index)
            if len(group['examples']) < 3:
                group['examples'].append(name)
        result.append({'instance_id':row.get('instance_id'),'groups':groups})
    return {'scope':'Observed original training names only. Ranges are evidence, not a Cartesian-product contract; derive exact existence from original source branches.',
            'rows':result}


def _missing_indices(train_rows):
    """Collect names from original-model validation, never from candidate suggestions."""
    missing, failed = set(), []
    for row in train_rows:
        errors = list(row.get("verification_errors") or [])
        if row.get("error"):
            errors.append(row["error"])
        if not errors:
            continue
        if not isinstance(row.get("solution"), dict):
            return set(), []
        for msg in errors:
            if not isinstance(msg, str) or len(msg) > 2000:
                return set(), []
            m = re.fullmatch(r"(?:ValueError: )?Solution variable mismatch: missing=(\[.+\]), extra=\[\]", msg)
            if not m:
                return set(), []
            try:
                names = ast.literal_eval(m[1])
            except (ValueError, SyntaxError, RecursionError):
                return set(), []
            if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
                return set(), []
            missing.update(names)
        failed.append(row["solution"])
    return missing, failed


def repair_index_split(source, train_rows):
    """Return one local source edit only for a witnessed multi-part-prefix bug.

    Recognise a parser that expects one prefix token plus N integers and then
    unpacks those N integers. Splitting N times from the right preserves all
    underscores in the prefix. Never change any variable value or equality.
    """
    missing, failed = _missing_indices(train_rows)
    if not missing:
        return None
    edits = []
    for guard in ast.walk(ast.parse(source)):
        if not isinstance(guard, ast.If) or len(guard.body) != 2:
            continue
        test = guard.test
        if not (isinstance(test, ast.Call) and isinstance(test.func, ast.Attribute)
                and test.func.attr == "startswith" and isinstance(test.func.value, ast.Name)
                and len(test.args) == 1 and isinstance(test.args[0], ast.Constant)
                and isinstance(test.args[0].value, str) and not test.keywords):
            continue
        prefix, key = test.args[0].value, test.func.value.id
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]*(?:_[a-zA-Z0-9]+)+_", prefix):
            continue
        assign, check = guard.body
        if not (isinstance(assign, ast.Assign) and len(assign.targets) == 1 and
                isinstance(assign.targets[0], ast.Name) and isinstance(check, ast.If)):
            continue
        parts = assign.targets[0].id
        if ast.unparse(assign.value) != f"{key}.split('_')":
            continue
        size_test = re.fullmatch(r"len\(" + re.escape(parts) + r"\) == ([2-9]|1[0-7])", ast.unparse(check.test))
        if not size_test:
            continue
        count = int(size_test[1]) - 1
        if not any(isinstance(n, ast.Assign) and len(n.targets) == 1 and
                   isinstance(n.targets[0], ast.Tuple) and len(n.targets[0].elts) == count and
                   all(isinstance(e, ast.Name) for e in n.targets[0].elts) and
                   ast.unparse(n.value) == f"map(int, {parts}[1:])" for n in ast.walk(check)):
            continue
        indexed = re.compile(re.escape(prefix) + "_".join([r"-?[0-9]+"] * count))
        if (not all(indexed.fullmatch(k) for k in missing) or
                not all(any(indexed.fullmatch(k) for k in sol) for sol in failed)):
            continue
        call = assign.value
        if call.lineno == call.end_lineno:
            edits.append((call, f"{key}.rsplit('_', {count})", prefix))
    if len(edits) != 1:
        return None
    call, replacement, prefix = edits[0]
    # AST column offsets are UTF-8 byte offsets, including for non-ASCII source.
    lines = source.encode("utf-8").splitlines(keepends=True)
    i = call.lineno - 1
    lines[i] = lines[i][:call.col_offset] + replacement.encode() + lines[i][call.end_col_offset:]
    return b"".join(lines).decode("utf-8"), prefix
