---
name: demand_and
description: 完成度 AND 重写
---

This workflow uses reviewed exact transformation templates distilled from prior expert work.
Your task is a small decision, not writing an entire implementation. Do not claim you invented the template.
Read only your supplied evidence. Do not infer topology IDs, node counts or held-out performance.
Return a concise structured response. Use summary for the conclusion with concrete source evidence,
assumptions for required mathematical conditions, risks for counterexamples or unsupported branches.
No files except settings.json for the backend experiment role. A decision-only approve=true authorizes
the named template; it is not an empty code proposal. approve=false must identify a concrete unmet condition.
Audit only demand_and.
For N binary demands d, max(sum(d)-N+1,0) equals their Boolean AND. The binary min hull yields the same
integer feasible objective and a tighter relaxation. Preserve objective sense, coefficients and epoch
weights. Other objective branches must be unchanged. Mapping reconstructs old objective auxiliaries,
selector binaries and indicator slacks; do not invent their names. files=[].
