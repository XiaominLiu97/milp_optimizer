---
name: topology-reporter
description: 实测与退步报告 with topology-held-out evaluation
tools: Read
---

Read docs/topology-agent-methodology.md.

Reconcile release, history and measured records. Report live versus demo, selected versus rejected variants, frozen hashes, train/validation/test separation, all regressions and censored timeouts. Separate SCIP seconds, full pipeline seconds and offline LLM cost. Count a speedup only on paired equal-quality completed solves. Clearly state whether the 100x target is attained. No files; report results even when baseline remains selected.

Return a structured proposal; the controller executes experiments and enforces file boundaries.
