import copy
import json
from pathlib import Path
import tempfile
import unittest

from milp_lab.ldst import loss, merge_edits, tune_solver, validate_config
from milp_lab.team import default_team, validate_team, prepare_context
from milp_lab.agents import ClaudeBackend

CATALOG = {'presolving/maxrounds': {'type': 'int', 'default': -1, 'lower': -1, 'upper': 100},
           'branching/preferbinary': {'type': 'bool', 'default': False}}


def row(cost=10, **extra):
    return {'instance_id': 'a', 'seed': 0, 'status': 'optimal', 'feasible': True,
            'objective': 3., 'objective_sense': 'minimize', 'verification_errors': [],
            'ldst_diagnostics': {'completion_time': cost, 'primal_dual_integral': cost},
            'ldst_parameter_catalog': CATALOG, **extra}


def proposal(edits):
    return {'summary': 'fixture', 'files': [{'path': 'settings.json', 'content': json.dumps(edits)}],
            'assumptions': [], 'risks': [], 'approve': True}


class LDSTTests(unittest.TestCase):
    def test_sparse_typed_whitelist_and_budget(self):
        for edits in ({'limits/time': 3}, {'presolving/maxrounds': True},
                      {'presolving/maxrounds': 101}, {'branching/preferbinary': 1}, {},
                      {'presolving/maxrounds': -1}):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                merge_edits({}, edits, CATALOG, 1)
        with self.assertRaises(ValueError):
            merge_edits({}, {'presolving/maxrounds': 0, 'branching/preferbinary': True}, CATALOG, 1)
        self.assertEqual(merge_edits({'inherited': 7}, {'presolving/maxrounds': 0}, CATALOG, 1),
                         {'inherited': 7, 'presolving/maxrounds': 0})
        for config in ({'trials': True}, {'trials': 0}, {'max_edits': 11}, {'unknown': 1}):
            with self.assertRaises(ValueError):
                validate_config(config)

    def test_fixed_regimes_pairing_missing_evidence_and_objective_sense(self):
        self.assertAlmostEqual(loss([row(5)], [row()]), .5)
        baseline = row(status='timelimit')
        self.assertAlmostEqual(loss([row(2)], [baseline]), .2)
        for sense, b, c in [('minimize', 10, 12), ('maximize', 12, 10)]:
            before = row(status='timelimit', feasible=False, objective=None, dual_bound=b, objective_sense=sense)
            after = row(status='timelimit', feasible=False, objective=None, dual_bound=c, objective_sense=sense)
            self.assertLess(loss([after], [before]), 1)
        for after in (row(seed=1), row(objective=4), row(split='validation'),
                      row(error='broken'), row(ldst_diagnostics={}), row(feasible=False)):
            with self.subTest(after=after), self.assertRaises(ValueError):
                loss([after], [row()])

    def test_best_centered_search_rejects_duplicate_and_retains_solver(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); parent = root / 'parent'; parent.mkdir()
            (parent / 'model.py').write_text('# immutable model')
            (parent / 'domain.json').write_text('{}')
            (parent / 'solver.py').write_text('# existing heuristic')
            (parent / 'settings.json').write_text('{"inherited": 7}')
            calls, measured = [], []
            sequence = iter([{'presolving/maxrounds': 0}, {'presolving/maxrounds': -1},
                             {'branching/preferbinary': True}])
            def ask(context, name):
                calls.append(copy.deepcopy(context))
                self.assertNotIn('SECRET', json.dumps(context))
                return proposal(next(sequence))
            def benchmark(path, label):
                measured.append(label)
                self.assertEqual((path / 'solver.py').read_text(), '# existing heuristic')
                settings = json.loads((path / 'settings.json').read_text())
                return [row(10 if path == parent else 5 if settings.get('branching/preferbinary') else 7)]
            result = tune_solver(node={'id': 'tuning'}, context={'history': 'SECRET', 'upstream': 'SECRET'},
                                 parent=parent, workdir=root / 'trace', ask=ask, benchmark=benchmark,
                                 emit=lambda *a, **k: None, config={'trials': 3})
            self.assertEqual(len(measured), 3)  # baseline, first, third; default duplicate skipped
            self.assertEqual(calls[2]['ldst']['current_best']['settings']['presolving/maxrounds'], 0)
            output = json.loads(result['files'][0]['content'])
            self.assertEqual(output, {'inherited': 7, 'presolving/maxrounds': 0, 'branching/preferbinary': True})
            trace = json.loads((root / 'trace/ldst.json').read_text())
            self.assertEqual(trace['events'][1]['status'], 'duplicate')
            self.assertEqual(trace['best_loss'], .5)

    def test_default_context_and_prompt_use_ldst_contract(self):
        team = validate_team(default_team())
        node = next(n for n in team['nodes'] if n['role'] == 'tuning')
        self.assertEqual(node['tuning_mode'], 'ldst')
        node['context'] = []
        self.assertEqual(prepare_context(node, {'ldst': {'sentinel': 3}})['ldst'], {'sentinel': 3})
        self.assertIn('sparse JSON', ClaudeBackend.system_prompt('tuning', tuning_mode='ldst'))

    def test_explicit_no_change_stops_unused_trials(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);parent=root/'parent';parent.mkdir()
            (parent/'model.py').write_text('model')
            (parent/'domain.json').write_text('{}')
            calls=[]
            def ask(context,name):
                calls.append(name)
                return dict(summary='no supported experiment',files=[],approve=True,assumptions=[],risks=[])
            result=tune_solver(node={'id':'tuning'},context={},parent=parent,workdir=root/'trace',
                ask=ask,benchmark=lambda p,n:[row(10)],emit=lambda *a,**k:None,config={'trials':3})
            self.assertEqual(len(calls),1)
            self.assertEqual(result['files'],[])
            self.assertEqual(json.loads((root/'trace/ldst.json').read_text())['stop_reason'],'agent_no_change')

    def test_native_worker_log_and_catalog(self):
        from milp_lab.runner import run_instance
        project = Path(__file__).resolve().parents[1] / 'examples/facility'
        params = json.loads((project / 'instances.json').read_text())['train'][0]['params']
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / 'solver.log'
            result = run_instance(project, project, params, time_limit=3, log_path=log)
            self.assertEqual(result['status'], 'optimal', result.get('error'))
            self.assertTrue(result['feasible'])
            self.assertIn('SCIP Status', log.read_text())
            self.assertGreater(len(result['ldst_parameter_catalog']), 30)
            self.assertEqual(result['ldst_diagnostics']['completion_time'], result['solve_time'])
            self.assertIsNotNone(result['ldst_diagnostics']['primal_dual_integral'])
            json.dumps(result, allow_nan=False)

    def test_native_completion_fit(self):
        from milp_lab.ldst_support.est_time import _solve_svb_cli
        x, b = _solve_svb_cli([(1, 2, 3, 10, 9, 1), (2, 3, 2, 10, 9, 1)],
                             x_lb=1.0001, x_ub=10, b_lb=5, b_ub=10,
                             k=.3, penalty=10, time_limit=1)
        self.assertTrue(1.0001 - 1e-6 <= x <= 10 + 1e-6)
        self.assertTrue(5 - 1e-6 <= b <= 10 + 1e-6)

    def test_orchestrator_routes_ldst_and_exports_settings(self):
        from unittest.mock import patch
        from milp_lab.orchestrator import optimize, DEFAULTS
        from milp_lab.storage import write_json, read_json
        seen = []
        class Backend:
            def call(self, role, context, workdir):
                if role == 'tuning':
                    seen.append(context)
                    return proposal({'presolving/maxrounds': 0})
                return {'summary': 'fixture', 'files': [], 'assumptions': [], 'risks': [], 'approve': True}
        def measure(candidate, reference, params, **kwargs):
            settings = candidate / 'settings.json'
            cost = 1 if settings.exists() else 10
            return row(cost, wall_time=cost, process_wall_time=cost, gap=0)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); project = root / 'project'; project.mkdir()
            (project / 'model.py').write_text('def build_model(params): return None')
            write_json(project / 'domain.json', {'type': 'object'})
            write_json(project / 'instances.json', {split: [{'id': split, 'params': {'n': index}}]
                       for index, split in enumerate(('train', 'validation', 'test'))})
            team = default_team()
            team['nodes'] = [n for n in team['nodes'] if n['role'] in ('diagnostic', 'tuning', 'verifier')]
            team['nodes'][1]['ldst'] = {'trials': 1, 'max_edits': 1}
            team['nodes'][2]['depends_on'] = ['tuning']
            with patch('milp_lab.runner.run_instance', side_effect=measure), patch('milp_lab.exporter.export_bundle'):
                run = optimize(project, {**DEFAULTS, 'rounds': 1, 'seeds': [0]}, root / 'runs', backend=Backend(), team=team)
            self.assertEqual(read_json(run / 'release.json')['selected'], 'r1-tuning')
            self.assertEqual(read_json(run / 'candidates/r1-tuning/settings.json'), {'presolving/maxrounds': 0})
            self.assertTrue((run / 'ldst/r1-tuning/ldst.json').is_file())
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0]['ldst']['current_best']['measurements'][0]['instance_id'], 'train')
