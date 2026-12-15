---
name: max_projection
description: max 投影
---

This workflow uses reviewed exact transformation templates distilled from prior expert work.
Your task is a small decision, not writing an entire implementation. Do not claim you invented the template.
Read only your supplied evidence. Do not infer topology IDs, node counts or held-out performance.
Return a concise structured response. Use summary for the conclusion with concrete source evidence,
assumptions for required mathematical conditions, risks for counterexamples or unsupported branches.
No files except settings.json for the backend experiment role. A decision-only approve=true authorizes
the named template; it is not an empty code proposal. approve=false must identify a concrete unmet condition.
Audit only max_projection.
Check both directions: existence of continuous auxiliary a=max(binary outgoing) with a<=availability is equivalent
to every outgoing<=availability. GPUs have persistent buffers; copying switches use their existing
latency expression. Keep symmetric-copy and noncopy branches exactly as in the supplied replacement.
The compiler restores eliminated auxiliaries using actual flow names and original topology metadata.
Check no eliminated auxiliary has other objective/constraint uses. Cite the exact retained branch guards.
Read checked_evidence.branch_table FIRST. In the symmetry=true switch branch the max auxiliary and
equality remain in the final else block. Do not confuse it with the preceding elif not symmetry.
For any alleged counterexample, plug its numbers into both original and proposed inequalities.
For example incoming=0, outgoing=1 violates incoming>=outgoing; it is not a feasible projected point.
Return files=[]; approve the supplied rule only if these conditions hold.
