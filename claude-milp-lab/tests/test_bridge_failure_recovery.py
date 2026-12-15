"""Local bridge fixtures: precise failures and bounded reasoning exhaustion."""
from contextlib import contextmanager
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from milp_lab.bridge import _retry_after, make_server

LOCAL_KEY = 'sk-local-bridge-recovery-fixture-key'
PRIVATE = 'private-error-or-prompt-must-not-leak'


class BridgeRecoveryTests(unittest.TestCase):
    def test_retry_after_supports_http_dates_and_rejects_invalid_dates(self):
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime
        future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=90), usegmt=True)
        self.assertIn(_retry_after(future), range(88, 92))
        self.assertEqual(_retry_after('Wed, 21 Oct 2015 07:28:00 GMT'), 0)
        self.assertIsNone(_retry_after('no date'))
    @contextmanager
    def bridge(self, opener, **options):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp, 'metadata.jsonl')
            env = {'UPSTREAM_BASE_URL': 'http://127.0.0.1:9/v1', 'UPSTREAM_MODEL': 'fixture',
                   'UPSTREAM_API_KEY': PRIVATE, 'MILP_GATEWAY_KEY': LOCAL_KEY, 'MILP_BRIDGE_LOG': str(log)}
            server = make_server({**env, **options}, port=0, timeout=300)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            with patch('milp_lab.bridge.build_opener', return_value=opener):
                thread.start()
                try:
                    yield f'http://127.0.0.1:{server.server_port}/v1/messages', log
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2)

    def post(self, url, model='milp-agent'):
        request = Request(url, data=json.dumps({'model': model, 'max_tokens': 4096,
                          'messages': [{'role': 'user', 'content': PRIVATE}]}).encode(),
                          headers={'x-api-key': LOCAL_KEY, 'content-type': 'application/json'})
        return urlopen(request, timeout=5)

    def response(self, message, finish='length', reasoning=4096):
        remote = MagicMock(status=200)
        remote.__enter__.return_value = remote
        remote.read.return_value = json.dumps({'choices': [{'message': message, 'finish_reason': finish}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 4096,
                      'completion_tokens_details': {'reasoning_tokens': reasoning}}}).encode()
        opener = MagicMock()
        opener.open.return_value = remote
        return opener

    def assert_private_absent(self, *values):
        for value in values:
            self.assertNotIn(PRIVATE, value)
            self.assertNotIn(LOCAL_KEY, value)

    def test_rate_limit_retries_same_payload_once_within_deadline(self):
        for delay, count, succeeds in [('2', 2, True), ('900', 1, False), (None, 2, False)]:
            with self.subTest(delay=delay):
                opener = self.response({'content':'ok'})
                def limited():
                    return HTTPError('http://localhost', 429, PRIVATE,
                                     {} if delay is None else {'Retry-After':delay}, None)
                opener.open.side_effect = [limited(), opener.open.return_value if succeeds else limited()]
                with patch('milp_lab.bridge.time.sleep') as sleep, self.bridge(opener) as (url, log):
                    if succeeds:
                        with self.post(url) as result:
                            self.assertEqual(json.load(result)['content'][0]['text'], 'ok')
                    else:
                        with self.assertRaises(HTTPError) as err:
                            self.post(url)
                        self.assertEqual(err.exception.code, 429)
                        if count == 1:
                            self.assertEqual(err.exception.headers['Retry-After'], delay)
                    if count == 2:
                        sleep.assert_called_once()
                        self.assertIn('rate_limit_retry', log.read_text())
                        if delay:
                            self.assertGreaterEqual(sleep.call_args.args[0], int(delay))
                    else:
                        sleep.assert_not_called()
                    self.assert_private_absent(log.read_text())
                self.assertEqual(opener.open.call_count, count)
                self.assertEqual(len({c.args[0].data for c in opener.open.call_args_list}), 1)

    def test_empty_reasoning_budget_failure_is_explicit_and_not_retryable(self):
        opener = self.response({'content': None, 'reasoning_content': PRIVATE})
        with self.bridge(opener) as (url, log):
            with self.assertRaises(HTTPError) as error:
                self.post(url)
            self.assertEqual(error.exception.code, 422)
            self.assertEqual(error.exception.headers['x-should-retry'], 'false')
            detail = error.exception.read().decode()
            self.assertIn('configure thinking disabled', detail)
        # The context cleans the log directory, so inspect while live below.
        opener.open.assert_called_once()
        self.assert_private_absent(detail)

    def test_header_timeout_after_reasoning_fallback_uses_reserved_third_route(self):
        opener = self.response({'content':None, 'reasoning_content':PRIVATE})
        opener.open.side_effect = [opener.open.return_value, URLError(socket.timeout()),
                                   self.response({'content':'ok'}).open.return_value]
        with self.bridge(opener, UPSTREAM_MODELS='["primary","fixture","backup"]',
                         UPSTREAM_MODEL_OPTIONS='{"fixture":{"thinking":{"type":"disabled"}},"backup":{"thinking":{"type":"disabled"}}}',
                         MILP_HEADER_TIMEOUT_FALLBACK_MODEL='backup') as (url, log):
            with self.post(url, 'primary') as result:
                self.assertEqual(json.load(result)['content'][0]['text'], 'ok')
            self.assert_private_absent(log.read_text())
            self.assertIn('response_header_timeout',log.read_text())
        calls = opener.open.call_args_list
        payloads = [json.loads(c.args[0].data) for c in calls]
        self.assertEqual([p['model'] for p in payloads], ['primary','fixture','backup'])
        self.assertTrue(all(p['messages']==payloads[0]['messages'] for p in payloads))
        self.assertLessEqual(calls[1].kwargs['timeout'], 150)
        self.assertLessEqual(calls[2].kwargs['timeout'], 300)

    def test_read_timeout_does_not_replay_request_on_configured_backup(self):
        opener = self.response({'content':'unused'})
        opener.open.return_value.read.side_effect = socket.timeout()
        with self.bridge(opener, UPSTREAM_MODELS='["backup"]',
                         UPSTREAM_MODEL_OPTIONS='{"backup":{"thinking":{"type":"disabled"}}}',
                         MILP_HEADER_TIMEOUT_FALLBACK_MODEL='backup') as (url, _):
            with self.assertRaises(HTTPError) as err:
                self.post(url)
            self.assertEqual(err.exception.code, 504)
        opener.open.assert_called_once()

    def test_dual_header_timeout_keeps_budget_for_third_model(self):
        opener = self.response({'content':'ok'})
        opener.open.side_effect = [socket.timeout(), socket.timeout(), opener.open.return_value]
        with self.bridge(opener, UPSTREAM_MODELS='["b","c"]',
                         UPSTREAM_MODEL_OPTIONS=json.dumps({m:{'thinking':{'type':'disabled'}} for m in ['fixture','b','c']}),
                         MILP_HEADER_TIMEOUT_FALLBACK_MODEL='b', MILP_HEADER_TIMEOUT_SECONDARY_MODEL='c') as (url, _):
            with self.post(url) as result:
                self.assertEqual(json.load(result)['content'][0]['text'], 'ok')
        calls = opener.open.call_args_list
        self.assertEqual([json.loads(c.args[0].data)['model'] for c in calls], ['fixture','b','c'])
        self.assertLessEqual(calls[0].kwargs['timeout'], 100)
        self.assertLessEqual(calls[1].kwargs['timeout'], 150)

    def test_unparseable_completion_replaced_once_without_partial_tool_execution(self):
        for recovered in (True, False):
            with self.subTest(recovered=recovered):
                opener = self.response({'tool_calls':[{'id':'call', 'type':'function',
                    'function':{'name':'StructuredOutput', 'arguments':'{"unfinished":'}}]}, finish='length')
                broken = opener.open.return_value
                opener.open.side_effect = [broken, self.response({'content':'whole answer'}).open.return_value
                                           if recovered else broken]
                with self.bridge(opener, UPSTREAM_MODELS='["b","c"]',
                                 UPSTREAM_MODEL_OPTIONS=json.dumps({m:{'thinking':{'type':'disabled'}} for m in ['b','c']}),
                                 MILP_HEADER_TIMEOUT_FALLBACK_MODEL='b', MILP_HEADER_TIMEOUT_SECONDARY_MODEL='c') as (url, log):
                    if recovered:
                        with self.post(url) as result:
                            self.assertEqual(json.load(result)['content'], [{'type':'text','text':'whole answer'}])
                    else:
                        with self.assertRaises(HTTPError) as err:
                            self.post(url)
                        self.assertEqual(err.exception.code, 502)
                    self.assertIn('invalid_upstream_completion', log.read_text())
                    self.assert_private_absent(log.read_text())
                self.assertEqual(opener.open.call_count, 2)

    def test_successful_header_failover_skips_bad_route_until_cooldown_expires(self):
        opener = self.response({'content':'ok'})
        ok = opener.open.return_value
        opener.open.side_effect = [socket.timeout(), ok, ok, ok]
        with self.bridge(opener, UPSTREAM_MODELS='["backup"]',
                         UPSTREAM_MODEL_OPTIONS='{"backup":{"thinking":{"type":"disabled"}}}',
                         MILP_HEADER_TIMEOUT_FALLBACK_MODEL='backup') as (url, log):
            with patch('milp_lab.bridge.time.monotonic', return_value=100):
                for _ in range(2):
                    with self.post(url) as result:
                        self.assertEqual(json.load(result)['content'][0]['text'], 'ok')
            with patch('milp_lab.bridge.time.monotonic', return_value=702):
                with self.post(url) as result:
                    self.assertEqual(json.load(result)['content'][0]['text'], 'ok')
            self.assertIn('route_cooldown',log.read_text())
        self.assertEqual([json.loads(c.args[0].data)['model'] for c in opener.open.call_args_list],
                         ['fixture','backup','backup','fixture'])

    def test_reasoning_only_switches_to_configured_non_thinking_route_once(self):
        for second_usable in (True, False):
            primary = self.response({'content': None, 'reasoning_content': PRIVATE})
            secondary = self.response({'content':'ok'} if second_usable else {'content':None})
            primary.open.side_effect = [primary.open.return_value, secondary.open.return_value]
            with self.bridge(primary, UPSTREAM_MODELS='["original","fixture"]',
                             UPSTREAM_MODEL_OPTIONS='{"fixture":{"thinking":{"type":"disabled"}}}') as (url, log):
                if second_usable:
                    with self.post(url, 'original') as response:
                        self.assertEqual(json.load(response)['content'][0]['text'], 'ok')
                else:
                    with self.assertRaises(HTTPError) as error:
                        self.post(url, 'original')
                    self.assertEqual(error.exception.code, 422)
                self.assert_private_absent(log.read_text())
                records = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertTrue(any(r.get('fallback_model')=='fixture' for r in records))
            first, retry = [json.loads(call.args[0].data) for call in primary.open.call_args_list]
            self.assertEqual((first['model'], retry['model']), ('original','fixture'))
            self.assertEqual(first['messages'], retry['messages'])
            self.assertEqual(retry['thinking'], {'type':'disabled'})

    def test_exhaustion_metadata_is_safe_and_contains_evidence(self):
        with self.bridge(self.response({'content': None, 'reasoning_content': PRIVATE})) as (url, log):
            with self.assertRaises(HTTPError):
                self.post(url)
            # shutdown waits until the handler has recorded its finally block.
            # A completed request's response may precede that block slightly;
            # polling a local file is bounded to avoid racing the assertions.
            import time
            for _ in range(100):
                events = [json.loads(line) for line in log.read_text().splitlines()]
                if events[-1]['event'] == 'request_finished':
                    break
                time.sleep(.01)
            event = events[-1]
            self.assertEqual(event['failure_kind'], 'reasoning_budget_exhausted')
            self.assertEqual(event['reasoning_tokens'], 4096)
            self.assertEqual(event['status'], 422)
            self.assertEqual(event['upstream_phase'], 'response_received')
            self.assert_private_absent(log.read_text())

    def test_empty_reasoning_with_stop_instead_of_length_also_fails_fast(self):
        # Some compatible providers report stop even when reasoning consumed
        # the entire output allocation. Whitespace is not a usable proposal.
        for content in (None, '', ' \n\t'):
            opener = self.response({'content': content, 'reasoning_content': PRIVATE},
                                   finish='stop', reasoning=4095)
            with self.subTest(content=content), self.bridge(opener) as (url, log):
                with self.assertRaises(HTTPError) as error:
                    self.post(url)
                self.assertEqual(error.exception.code, 422)
                self.assertEqual(error.exception.headers['x-should-retry'], 'false')
                self.assertIn('without usable text or tools', error.exception.read().decode())
            opener.open.assert_called_once()

    def test_partial_text_or_tools_are_not_misclassified_as_reasoning_only(self):
        messages = [ {'content': 'partial code'},
                     {'content': None, 'tool_calls': [{'id': 'c1', 'type': 'function',
                       'function': {'name': 'StructuredOutput', 'arguments': '{}'}}]}]
        for message in messages:
            with self.subTest(message=message), self.bridge(self.response(message)) as (url, log):
                with self.post(url) as result:
                    answer = json.load(result)
                self.assertEqual(answer['stop_reason'], 'max_tokens')
                self.assertTrue(answer['content'])

    def test_empty_response_without_reasoning_evidence_preserves_existing_protocol(self):
        with self.bridge(self.response({'content': None}, reasoning=None)) as (url, log):
            with self.post(url) as result:
                answer = json.load(result)
            self.assertEqual(answer['stop_reason'], 'max_tokens')

    def test_connection_and_two_timeout_phases_are_distinct(self):
        for kind in ('connection', 'headers', 'response'):
            opener = self.response({'content': 'unused'})
            if kind == 'connection':
                opener.open.side_effect = URLError(PRIVATE)
            elif kind == 'headers':
                opener.open.side_effect = URLError(socket.timeout(PRIVATE))
            else:
                opener.open.return_value.read.side_effect = socket.timeout(PRIVATE)
            with self.subTest(kind=kind), self.bridge(opener) as (url, log):
                with self.assertRaises(HTTPError) as error:
                    self.post(url)
                self.assertEqual(error.exception.code, 504)
                detail = error.exception.read().decode()
                expected = {'connection': 'gateway reachability', 'headers': 'waiting for response headers',
                            'response': 'reading the response'}[kind]
                self.assertIn(expected, detail)
                self.assert_private_absent(detail)
            opener.open.assert_called_once()


if __name__ == '__main__':
    unittest.main()
