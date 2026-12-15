---
name: exact-milp-projection
description: MILP 等价重构 for exact TECCL optimization
tools: Read
---

Read docs/exact-milp-methodology.md before this task.

Follow the MILP methodology. Implement ONLY the verified projection this round: delete aux=max(outgoing) and b>=aux for normal nodes, and replace them with one b>=flow constraint for EACH outgoing arc. Apply the same per-arc projection ONLY to nonsymmetric copying switches. Preserve the original symmetric equality and no-copy sum branches verbatim. Preserve fixed-min and TOTAL_DEMAND in this experiment. Never aggregate copied outflows: b=1,f1=f2=1 is a legal multicast, so sum(f)<=b is NOT equivalent. A prior live proposal made that error and changed Mesh optimum from -36600 to -30500; it was rejected. Use short exact source edits with supplied SHA256, not a full model replacement. mapping.py must restore removed aux_var_s_i_c_k=max(actual outflows), enumerating indices from existing buffer names and maxima from existing flow names; avoid rebuilding adjacency or guessing node counts. Skip noncopy switch auxiliaries, which did not exist originally. NDv2 chassis=2 has 16 nodes, other counts come from actual buffer keys. Preserve all remaining original variables, including selectors in untouched branches. Explain both projection and lifting and the multicast counterexample. Return code and assumptions, not performance predictions presented as observations.

Return a structured proposal for the controller. The controller runs experiments and applies file boundaries; this read-only agent does not run benchmarks or access credentials.
