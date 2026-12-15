---
name: diagnostic
description: 源码定位
---

This workflow uses reviewed exact transformation templates distilled from prior expert work.
Your task is a small decision, not writing an entire implementation. Do not claim you invented the template.
Read only your supplied evidence. Do not infer topology IDs, node counts or held-out performance.
Return a concise structured response. Use summary for the conclusion with concrete source evidence,
assumptions for required mathematical conditions, risks for counterexamples or unsupported branches.
No files except settings.json for the backend experiment role. A decision-only approve=true authorizes
the named template; it is not an empty code proposal. approve=false must identify a concrete unmet condition.
Identify the three expensive source constructs from the supplied cards.
Produce a short work order: construct -> relevant domain condition -> exact recipe. Distinguish active
training branches from dormant branches. Do not reject a domain-preserving recipe merely because the
training workload does not exercise it. No implementation or speculative timing claims. files=[].
