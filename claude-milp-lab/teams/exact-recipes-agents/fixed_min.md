---
name: fixed_min
description: min 固定值消除
---

This workflow uses reviewed exact transformation templates distilled from prior expert work.
Your task is a small decision, not writing an entire implementation. Do not claim you invented the template.
Read only your supplied evidence. Do not infer topology IDs, node counts or held-out performance.
Return a concise structured response. Use summary for the conclusion with concrete source evidence,
assumptions for required mathematical conditions, risks for counterexamples or unsupported branches.
No files except settings.json for the backend experiment role. A decision-only approve=true authorizes
the named template; it is not an empty code proposal. approve=false must identify a concrete unmet condition.
Audit only fixed_min.
For a nonempty collection of binary demand variables, min(d)==1 iff every d==1. Preserve the original
epoch offset, demanded-pair filtering and switch_to_gpu_link_on guard. Auxiliary is restored as min(d).
Check consumers and the supplied replacement, including inactive training branches. files=[].
