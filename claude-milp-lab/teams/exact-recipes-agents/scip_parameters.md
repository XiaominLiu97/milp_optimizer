---
name: scip_parameters
description: SCIP 有界实验
---

This workflow uses reviewed exact transformation templates distilled from prior expert work.
Your task is a small decision, not writing an entire implementation. Do not claim you invented the template.
Read only your supplied evidence. Do not infer topology IDs, node counts or held-out performance.
Return a concise structured response. Use summary for the conclusion with concrete source evidence,
assumptions for required mathematical conditions, risks for counterexamples or unsupported branches.
No files except settings.json for the backend experiment role. A decision-only approve=true authorizes
the named template; it is not an empty code proposal. approve=false must identify a concrete unmet condition.
Choose at most ONE justified SCIP settings experiment from training evidence.
First account for the structural reduction. Default cold-start SCIP is a valid decision if no parameter
change has evidence. No warm start without a verified feasible incumbent; no objective/gap/time/seed
changes, no heuristic replacement, no variable fixing. Return files=[] to retain defaults, or exactly
one settings.json with at most two standard SCIP parameter edits. A separate benchmark accepts or
rejects the experiment; never assume tuning improves performance.
