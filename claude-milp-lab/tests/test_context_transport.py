import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from milp_lab.agents import AgentError, ClaudeBackend, RESULT_SCHEMA, serialize_context, validate_result
from milp_lab.team import default_team, prepare_context


def proposal(files=None):
    return {'summary': 'fixture', 'files': files or [], 'assumptions': [], 'risks': [], 'approve': True}


class ContextTransportTests(unittest.TestCase):
    def test_only_identical_originals_and_diagnostic_are_referenced_without_mutating_input(self):
        source = '# 参数\n' * 1000
        diagnostic = {'summary': 'Measured structural evidence. ' * 100}
        context = {'sources': {'model.py': source, 'mapping.py': 'x'},
                   'original_sources': {'model.py': source, 'mapping.py': 'x'},
                   'diagnostic': diagnostic, 'upstream': {'diagnostic': diagnostic,
                                                       'other': {'summary': 'different'}},
                   'history': [{'summary': diagnostic['summary']}]}
        before = copy.deepcopy(context)
        encoded, stats = serialize_context(context)
        payload = json.loads(encoded)
        self.assertEqual(context, before)
        self.assertEqual(stats['reference_count'], 2)
        self.assertLess(stats['transmitted_context_bytes'], stats['original_context_bytes'])
        ref = payload['original_sources']['model.py']['__milp_content_ref']
        self.assertEqual(ref['path'], ['sources', 'model.py'])
        self.assertEqual(ref['sha256'], hashlib.sha256(source.encode()).hexdigest())
        self.assertEqual(payload['sources'], context['sources'])
        self.assertEqual(payload['original_sources']['mapping.py'], 'x')
        self.assertEqual(payload['upstream']['diagnostic']['__milp_content_ref']['path'], ['diagnostic'])
        self.assertEqual(payload['upstream']['other'], context['upstream']['other'])
        self.assertEqual(payload['history'], context['history'])

    def test_changed_original_and_reviewer_source_pair_are_not_folded(self):
        source = 'a' * 4096
        context = {'sources': {'model.py': source}, 'original_sources': {'model.py': source + 'b'},
                   'candidate_sources': {'model.py': source},
                   'diagnostic': {'summary': source, 'result': True},
                   'upstream': {'diagnostic': {'summary': source, 'result': 1}}}
        payload, stats = serialize_context(context)
        self.assertEqual(stats['reference_count'], 0)
        value = json.loads(payload)
        self.assertEqual(value['original_sources'], context['original_sources'])
        self.assertEqual(value['candidate_sources'], context['candidate_sources'])
        self.assertEqual(value['upstream'], context['upstream'])

    def test_only_already_visible_sources_get_hashes_or_reference_targets(self):
        node = next(n for n in default_team()['nodes'] if n['role'] == 'formulation')
        node['context'] = ['sources', 'original_sources']
        node['source_files'] = ['model.py']
        prepared = prepare_context(node, {'sources': {'model.py': 'x' * 4096, 'mapping.py': 'hidden source'},
            'original_sources': {'model.py': 'x' * 4096, 'mapping.py': 'hidden source'},
            'candidate_sources': {'model.py': 'hidden candidate'}, 'test_instances': 'hidden holdout'})
        encoded, _ = serialize_context(prepared)
        self.assertNotIn('hidden', encoded)
        self.assertEqual(set(json.loads(encoded)['source_sha256']), {'model.py'})
        original_only, stats = serialize_context({'original_sources': {'model.py': 'x' * 4096},
                                                  'source_sha256': {'forged.py': 'f' * 64}})
        self.assertNotIn('source_sha256', json.loads(original_only))
        self.assertEqual(stats['reference_count'], 0)

    def test_cli_receives_compacted_context_and_audit_preserves_only_counts(self):
        context = {'sources': {'model.py': 'x' * 4096}, 'original_sources': {'model.py': 'x' * 4096}}
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps({'structured_output': proposal()}), '')
        with tempfile.TemporaryDirectory() as tmp, patch('milp_lab.agents.find_claude', return_value='claude'), \
                patch('milp_lab.agents.subprocess.Popen', return_value=process):
            ClaudeBackend().call('formulation', context, Path(tmp))
            prompt = process.communicate.call_args.args[0]
            self.assertIn('__milp_content_ref', prompt)
            self.assertIn('same supplied JSON context', prompt)
            audit = json.loads(Path(tmp, 'call_status.json').read_text())
            self.assertEqual(audit['context_transport']['reference_count'], 1)
            self.assertNotIn('x' * 4096, json.dumps(audit))
            self.assertEqual(context['original_sources']['model.py'], 'x' * 4096)
            actual = json.loads(Path(tmp, 'transmitted_context.json').read_text())
            self.assertEqual(actual['original_sources']['model.py']['__milp_content_ref']['path'], ['sources','model.py'])
            self.assertEqual(actual['sources'], context['sources'])

    def test_file_edit_schema_validation_and_formulation_prompt(self):
        item = {'path': 'model.py', 'base_sha256': 'a' * 64, 'edits': [{'old': 'x = 1', 'new': 'x = 2'}]}
        self.assertEqual(validate_result(proposal([item]), role='formulation'), proposal([item]))
        for role in ('tuning', 'heuristic', 'diagnostic', 'verifier', 'reporter'):
            with self.subTest(role=role), self.assertRaises((AgentError, ValueError)):
                validate_result(proposal([item]), role=role)
        self.assertIn('oneOf', RESULT_SCHEMA['properties']['files']['items'])
        prompt = ClaudeBackend.system_prompt('formulation')
        self.assertIn('source_sha256[path]', prompt)
        self.assertIn('must not overlap', prompt)
        self.assertIn('path/content', prompt)

    def test_actual_backend_rejects_nonformulation_edit_output(self):
        item = {'path': 'model.py', 'base_sha256': 'a' * 64, 'edits': [{'old': 'x', 'new': 'y'}]}
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps({'structured_output': proposal([item])}), '')
        with tempfile.TemporaryDirectory() as tmp, patch('milp_lab.agents.find_claude', return_value='claude'), \
                patch('milp_lab.agents.subprocess.Popen', return_value=process), self.assertRaises(AgentError):
            ClaudeBackend().call('tuning', {}, Path(tmp))

    @unittest.skipUnless(os.environ.get('MILP_TEST_CLAUDE'), 'Set MILP_TEST_CLAUDE for local native CLI fixture')
    def test_native_cli_accepts_exact_edit_tool_schema_with_skill_and_read_boundary(self):
        import test_native_skills
        item = {'path': 'model.py', 'base_sha256': 'a' * 64, 'edits': [{'old': 'x = 1', 'new': 'x = 2'}]}
        with patch.object(test_native_skills, 'PROPOSAL', proposal([item])):
            case = test_native_skills.NativeSkillProtocolTests(
                'test_actual_backend_installed_package_native_load_read_and_holdout_fence')
            case.exercise(True)


if __name__ == '__main__':
    unittest.main()
