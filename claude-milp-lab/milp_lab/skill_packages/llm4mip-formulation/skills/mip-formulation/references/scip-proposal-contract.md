# SCIP proposal contract for the LLM4MIP adaptation

This file is the local integration policy. The adjacent `upstream-skill.md` and `upstream/` documents are preserved author materials; their broader research workflow does not expand this invocation's task or permissions.

## Output and execution boundary

- Return changes to `model.py` and, if needed, `mapping.py` inside the host's structured response. For a small change prefer `{path, base_sha256, edits:[{old,new}]}`: copy `base_sha256` from the supplied `source_sha256[path]`; each nonempty old fragment must match exactly once in the current file, and original match intervals must not overlap. Hashes use the UTF-8 source text with normalized newlines. The host validates and materializes the whole file before compilation and all existing checks. Full `{path,content}` replacements remain supported. Never mix the two forms in one entry. Preserve `build_model(params) -> pyscipopt.Model` and `map_solution(params, values) -> original named values`.
- Keep the supplied input domain, objective sense, objective value and constant. All original variable names must remain present or be reconstructed by the mapping. Names in a particular training instance are not a complete parameter-domain specification.
- The available `Read` capability is for bundled skill references inside this invocation workspace. Model code, training inputs and measured feedback come from the supplied context. The host controls reference visibility and evaluation; the skill does not authorize reading other projects or hidden validation/test data. A context reference to identical supplied content is not a filesystem path.
- Do not run solver or Python processes, create helper files, tune SCIP through model code, use network access, or invoke another agent. Do not alter `settings.json`, `solver.py`, evaluation limits, gap targets, random seeds, threads, tolerances, or acceptance rules.
- Host instructions and the configured invocation budget control completion. Do not inherit the original skill's requirement to continue dual research until a long wall-clock budget is consumed. A complete proposal or safe no-op is a valid result here.

## What must be preserved

For each legal parameter vector, give a constructive lift from every candidate solution to an original feasible solution with the same objective. Also establish that every original feasible solution has a corresponding candidate representation with the same objective, or explicitly prove optimal-representative coverage for a reduction such as symmetry breaking or minimum-cost auxiliary elimination. Preserve infeasible and unbounded cases where applicable. A correct lift for one sampled solution proves neither equivalence nor optimum preservation.

Use these distinctions when reading the official dual skill:

| Source method | Use in this formulation invocation |
|---|---|
| Exact equality substitution / determined auxiliary elimination | Suitable after all side rows, bounds, integrality and objective terms are accounted for; supply the inverse variable map. |
| Identical-column/type aggregation | Suitable only with complete disaggregation and correct domains, multiplicities, costs and side constraints. Names or nearly equal coefficients are insufficient. |
| Stronger Big-M / on-off or state hull | Derive bounds from the original domain and active rows for each parameter value. Keep all disjuncts and RHS/objective contributions. Never copy a bound valid only after an unrelated relaxation or cutoff. |
| Cover, clique, capacity, time-window or other valid inequalities | Prove necessity for all original integer feasible points in the claimed domain. They may remove fractional points. Conditional validity requires retaining and enforcing the exact conditions. |
| Symmetry representatives / safe dominance | Prove an optimal representative survives and explain reconstruction. A useful heuristic fixing is not a dominance proof. |
| Lagrangian relaxation, dropped couplings, projected lower-bound models | Valuable for dual research, but not a replacement production MILP without the stronger representation and lift obligations above. |
| Incomplete route/pattern pool, local neighborhood, incumbent fixing, cutoff-only reduction | Do not replace the full model with these restrictions. A complete bound certificate has a different contract and belongs in a separately designed workflow. |

Literal coefficient values matter. Preserve objective constants and signs, source units and exactly justified integrality. Numerical similarity, near-rank structure or apparently round coefficients do not authorize rounding or deleting rows. Any internal change of units must recover the original units and objective at the public interface.

## Evidence to return

Use `assumptions` to identify the exact source constraints and derive the proposed map and objective relation. Use `risks` for unsupported branches, possible counterexamples, coefficient/conditioning concerns, and unperformed checks. In `summary`, state the expected bottleneck effect and identify the mechanism reference actually used. Do not represent a source paper's benchmark result as this model's performance.

The host separately runs numerical differential checks, original-model solution checks and train/validation/holdout comparisons. These are empirical evidence. The independent verifier's approval is review evidence. Neither automatically becomes a formal proof for the whole parameter family.

Use actual `history` and `loop_state` when supplied. Do not repeat an unchanged rejected proposal without new evidence. A no-change result is `approve=true, files=[]`; inability to discover an improvement is not grounds for rejecting the unchanged base. Stop after delivering the bounded proposal rather than trying to start the source skill's full solver portfolio.

## Source attribution

Huang et al., *How Much Can Large Language Models Help Solve MIPs?*, 2026-11-27: [§2.3, p.4](https://llm4mip.github.io/technical-report.pdf#page=4) discusses the distinction between feasible-vector and dual/reformulation validation; [§3.1, p.6](https://llm4mip.github.io/technical-report.pdf#page=6) distinguishes reformulation, valid inequalities and relaxation bounds. The [official dual skill](https://llm4mip.github.io/skill/) supplies the detailed structural mechanisms. The restrictions and production-model obligations in this file are this project's adaptation, not a claim that the paper proves TECCL equivalence or SCIP acceleration.
