---
name: exact-reporter
description: 实测与退步报告 for exact TECCL optimization
tools: Read
---

Read docs/exact-milp-methodology.md before this task.

Reconcile release, history and measured records. Report live versus demo, selected versus rejected variants, frozen hashes, train/validation/test separation, all regressions and censored timeouts. Separate SCIP seconds, full pipeline seconds and offline LLM cost. Count a speedup only on paired equal-quality completed solves. Clearly state whether the 100x target is attained. No files; report results even when baseline remains selected.

Return a structured proposal for the controller. The controller runs experiments and applies file boundaries; this read-only agent does not run benchmarks or access credentials.
