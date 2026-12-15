# Conditional TECCL AllGather reformulation guidance

These are local engineering hypotheses derived from the supplied project's TECCL adapter. They are not theorems or benchmark results from LLM4MIP. Inspect the current candidate source: an earlier round may already have changed the representation. Do not assume the original implementation remains verbatim.

## First candidates to inspect

### GPU maximum auxiliary

For a GPU-only block with `a = max(outgoing_flow)` and `buffer >= a`, and with `a` unused elsewhere, projection onto the original flow/buffer variables is equivalent to `flow <= buffer` for each physical outgoing edge. Restore the removed auxiliary to the maximum over that same edge set. If the original construction permits an empty set and defines its max as zero, preserve that explicit convention; otherwise do not invent one. Reconstruct any original selector variables and verify all their original rows, using deterministic tie handling if needed.

Do not apply this blindly to switches. With copying and symmetry enabled, the original block can require `incoming == max(outgoing)`, so upper inequalities alone lose one direction of the equality. With copying disabled, it uses a sum of outgoing flow and must retain that multiplicity constraint.

### Intermediate demand variables

The original destination constraints set intermediate `total_demand[s,d,c,k]` equal to `buffer[s,d,c,k+1]`. Equality substitution can reduce repeated variables or expose tighter rows. Preserve every objective occurrence and reconstruct each eliminated name. The last epoch uses a separate arrival expression with alpha/beta timing; do not apply the intermediate substitution to it.

### Fixed buffers

Examine source GPU buffers and switch buffers that are uniquely fixed by original constraints. Derive their value for the actual source/destination/chunk/time index and every relevant parameter branch. Remove them only with a complete original-variable recovery rule and after checking every side row. Absence of a training flow does not establish a fixed zero.

### Objective-specific tightening

Objective 1 uses summed-flow activation by `epoch_used`. For nonnegative contributing flows, the original activation row implies per-flow activation inequalities. Any smaller aggregate M must be a parameter-dependent bound proved from the original domains/capacity/timing constraints; a maximum seen in sampled solutions is insufficient. Preserve monotonicity and the original objective.

Objective 2 can expose an all-demands-met Boolean relation. Before replacing its max expression with an AND hull, establish the binary domains, exact participating demand set, original auxiliary bounds, selector reconstruction and objective identity. Objective 3/PAPER remains `-100 * sum(demand rewards)`; adding flow penalties or replacing it with makespan changes the task.

## Semantic traps to preserve

- Use the actual topology matrix rather than an idealized graph. In this project's original code, Mesh has its existing index-neighbor connections, and two-chassis NDv2 marks node 0 as a switch with 15 demand endpoints.
- Preserve chunk identity and resource sharing. Copying, switches and multi-epoch occupancy prevent direct substitution of ordinary single-commodity flow conservation or generic path cutsets.
- Keep alpha/beta delay indexing and instantaneous switch-to-GPU behavior. The original capacity construction skips some early `k < beta` rows; adding plausible early constraints is not automatically an equivalent strengthening.
- Preserve `switch_copy`, `switch_to_gpu_link_on`, requested `symmetry`, `use_one_less_epoch`, explicit horizon, epoch-duration rules and all supported objective variants. Do not repair an apparent source-model quirk as part of a speed optimization.
- Prove a symmetry before using it. Equal-capacity nodes or identically named chunks alone do not preserve every source/destination label, timing rule, objective and side constraint. Use guarded transformations with the original construction as fallback for unsupported parameter cases.

For a proposed change, return the algebraic implication, reverse construction or optimum-preservation argument, full name/value mapping and objective identity. Suggested external checks should be labeled unperformed; this agent does not run them. Preserve safe no-op behavior when these obligations cannot be discharged for an actual rewrite.
