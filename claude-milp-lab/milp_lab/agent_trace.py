"""Compact observable CLI activity, without persisting private thinking text."""
import json
from datetime import datetime, timezone


class AgentTrace:
    def __init__(self, workdir, sanitize):
        self.path = workdir / "trace.json"
        self.sanitize = sanitize
        self.offset = 0
        self.events = []
        self.total = 0
        self.phase = None
        self.tool = None
        self.result = None
        self.record("waiting")

    def record(self, phase, tool=None, detail=None):
        if (phase, tool) == (self.phase, self.tool) and detail is None:
            return
        self.phase, self.tool = phase, tool
        self.total += 1
        event = {"at": datetime.now(timezone.utc).isoformat(), "phase": phase}
        if tool:
            event["tool"] = self.sanitize(str(tool))[:200]
        if detail is not None:
            event["detail"] = self.sanitize(json.dumps(detail, ensure_ascii=False))[:4000]
        self.events = [*self.events[-199:], event]
        data = {"phase": phase, "tool": event.get("tool"), "events": self.events,
                "total": self.total, "truncated": self.total > len(self.events)}
        temp = self.path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)

    def feed(self, output, final=False):
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        output = output or ""
        end = len(output) if final else output.rfind("\n") + 1
        for line in output[self.offset:end].splitlines():
            try:
                self.consume(json.loads(line))
            except (ValueError, TypeError):
                continue
        self.offset = end

    def consume(self, row):
        if not isinstance(row, dict):
            return
        kind = row.get("type")
        if kind == "result":
            self.result = row
        elif kind == "stream_event":
            event = row.get("event", {})
            if event.get("type") == "message_start":
                self.record("waiting")
            if event.get("type") == "content_block_start":
                block = event.get("content_block", {})
                phase = {"thinking": "reasoning", "text": "responding", "tool_use": "tool_pending"}.get(block.get("type"))
                if phase:
                    self.record(phase, block.get("name"))
            if event.get("type") == "message_stop" and self.phase in {"reasoning", "responding"}:
                self.record("waiting")
        elif kind in {"assistant", "user"}:
            content = row.get("message", {}).get("content", [])
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    self.record("tool", block.get("name"), {"id": block.get("id"), "input": block.get("input")})
                elif block.get("type") == "tool_result":
                    self.record("tool_error" if block.get("is_error") else "tool_result", detail={"id": block.get("tool_use_id"), "result": block.get("content")})
                    self.record("waiting")
