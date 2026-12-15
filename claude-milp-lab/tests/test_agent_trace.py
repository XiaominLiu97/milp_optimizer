import json
from pathlib import Path
import tempfile
import unittest

from milp_lab.agent_trace import AgentTrace
from milp_lab.agents import redact
from milp_lab.studio import Studio


class TraceTests(unittest.TestCase):
    def test_partial_stream_tool_lifecycle_and_no_thinking_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace = AgentTrace(Path(tmp), redact)
            rows = [
                {"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "thinking", "thinking": "PRIVATE"}}},
                {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "PRIVATE"}}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "id": "t1", "input": {"file": "reference.md"}}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "done"}]}},
                {"type": "result", "structured_output": {"summary": "ok"}},
            ]
            output = "\n".join(json.dumps(r) for r in rows)
            trace.feed(output[:50].encode())
            self.assertEqual(trace.phase, "waiting")
            trace.feed(output.encode(), final=True)
            self.assertEqual([e['phase'] for e in trace.events], ['waiting', 'reasoning', 'tool', 'tool_result', 'waiting'])
            self.assertEqual(trace.result, rows[-1])
            self.assertNotIn('PRIVATE', trace.path.read_text())
            trace.feed(output.encode(), final=True)
            self.assertEqual(len(trace.events), 5)

    def test_bounded_trace_and_terminal_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace = AgentTrace(Path(tmp), redact)
            for i in range(220):
                trace.record('tool', 'Read', {'index': i})
            trace.record('failed', detail={'error': 'timeout'})
            data = json.loads(trace.path.read_text())
            self.assertEqual(len(data['events']), 200)
            self.assertTrue(data['truncated'])
            self.assertEqual(data['phase'], 'failed')

    def test_polling_omits_events_but_detail_retains_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            invocation = root / 'diagnostic'
            invocation.mkdir()
            (invocation / 'context.json').write_text('{}')
            trace = AgentTrace(invocation, redact)
            trace.record('tool', 'Read', {'file': 'reference.md'})
            studio = Studio.__new__(Studio)
            summary, _ = studio._read_agent(invocation, root, detail_budget=0)
            detail, _ = studio._read_agent(invocation, root)
            self.assertEqual(summary['trace']['phase'], 'tool')
            self.assertNotIn('events', summary['trace'])
            self.assertEqual(detail['trace']['events'][-1]['tool'], 'Read')
