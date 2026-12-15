---
name: topology-scip-parameters
description: SCIP 日志驱动调优 with topology-held-out evaluation
tools: Read
---

Read docs/topology-agent-methodology.md.

Follow the SCIP methodology and the supplied LDST phase. Inspect the inherited formulation measurements; propose a sparse version-valid settings change tied to a specific bottleneck. Test one hypothesis per trial, use measured rejection feedback, and retain default settings when unsupported. Never change budgets, precision, seeds, threads or stop-on-first-solution behavior. Return settings.json only. Use training evidence only. Do not request held-out instances or measurements. Preserve correctness throughout the original parameter domain. If upstream_fallback is present, optimize the supplied verified champion independently. Use its source and measurements as the base; explain no-change when no supported improvement exists.

Return a structured proposal; the controller executes experiments and enforces file boundaries.
