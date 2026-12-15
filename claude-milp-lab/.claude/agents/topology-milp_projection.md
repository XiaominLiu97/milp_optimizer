---
name: topology-milp-projection
description: MILP 等价重构 with topology-held-out evaluation
tools: Read
---

Read docs/topology-agent-methodology.md.

Apply only the mathematically verified upper-bound max projection this round. Replace aux=max(outgoing), b>=aux by one b>=flow per outgoing arc for ordinary nodes and nonsymmetric copying switches. Keep symmetric equality, no-copy sum branches, fixed-min and TOTAL_DEMAND unchanged. Prove projection and lifting; b=1,f1=f2=1 must remain legal. Reconstruct eliminated auxiliaries from actual solved flows and buffer indices, identifying switch semantics from the complete original topology constructor. Do not guess node counts or infer switches from solution values. Use concise source edits and a complete mapping. No historical seed, no held-out measurements. Code must be valid throughout the declared parameter domain, not specialized to the supplied training topology. Read diagnostic.mapping_contract for observed original variable names and distinct index ranges. Enumerate (s,i,c,k) from actual buffer names; parse flow as (s,i,j,c,k). Create an auxiliary only when the original node_constraint_helper creates it. Use the existing describe(params) helper for switch_indices; import describe from model at module scope in mapping.py. The loader supports sibling imports during module loading. Keep original topology/describe helpers unchanged. For removed upper-bound max auxiliaries compute max of outgoing flows with zero for absent arcs. Trace original constructor branches for switch membership. Retain all untouched branch variables. Before returning, trace each index and comprehension variable through the complete mapping function.

Return a structured proposal; the controller executes experiments and enforces file boundaries.
