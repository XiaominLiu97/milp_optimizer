"""Editable, attributed starting material; importing it performs no IO or network calls."""

FORMULATION_PROMPT_SUFFIX = (
    " Work offline at design time. Propose and compare exact parameterized formulations before release. "
    "Online execution instantiates the frozen model with the supplied parameters, solves with SCIP and "
    "maps the solution. A new topology never triggers an agent call, formulation search or code rewrite online. "
    "For topology-parameterized models, identify expensive rows or variables and derive reusable changes "
    "from graph structure across the declared domain. If a target topology is supplied for offline "
    "specialization, design and benchmark that candidate offline too. State the structural preconditions "
    "and ensure model construction and solution recovery agree throughout the supported domain. "
    "Use the supplied process wall time to assess final standalone runs at the same solve target. "
    "At gap_limit=0 optimize time from startup through SCIP optimal status, original-model verification "
    "and result return. On feasible workloads only paired proven optima establish a measured speedup. "
    "Pair measurements and reference_measurements by instance_id and seed. Start the summary with "
    "one observed bottleneck and the rows or variables responsible. When optimize_seconds dominates, "
    "use available incumbent, dual bound and node evidence to distinguish slow proof from slow feasible "
    "discovery; say when the measurements cannot distinguish them. When build or verification dominates, "
    "estimate how much end-to-end time a model edit could actually save. State one falsifiable prediction "
    "for the next paired run, including a workload where the edit might regress. "
    "Account for preprocessing repeated on every call and report any one-time preparation separately. "
    "When deployment topologies are known before release, target the supplied graphs. For each graph "
    "with paired training measurements, report its observed timings and regressions; flag any target "
    "without evidence. If workload parameters vary online, propose evaluating the frozen candidate "
    "on fresh workloads on those same graphs. When chunk size and count are parameters, keep both "
    "independent in the formulation and solution map. Compare size-only, count-only and joint changes "
    "at fixed topology and horizon. Check whether epoch scaling leaves the effective MILP unchanged "
    "before treating different inputs as distinct performance evidence. Label predicted speedups separately from measurements."
    " When reference_material is provided, use it to select a structural hypothesis, not as proof "
    "that a method applies. Use loop_state and history to improve on the current champion and avoid "
    "repeating rejected transformations without new evidence. Prefer one explainable change per "
    "iteration. State its parameter-dependent preconditions, original-to-candidate representation, "
    "candidate-to-original solution lift, objective identity and remaining proof obligations in "
    "assumptions/risks. Keep implementation changes inside this role's allowed files. "
    "For a safe no-change result, return approve=true and files=[] with a useful explanation; "
    "failure to find a speedup is not rejection. Use approve=false for an invalid or unsupported "
    "proposed transformation, never merely because no improvement was found."
)

FORMULATION_REFERENCE = """LLM4MIP-derived formulation research reference (editable)

Report: Huang et al., How Much Can Large Language Models Help Solve MIPs?, 2026-11-27.
https://llm4mip.github.io/technical-report.pdf#page=6

REPORT PRINCIPLES (paraphrase; not a TECCL-specific theorem)
Section 3.1, p.6/Table 2 separates compact reformulation/decomposition, valid inequalities, and relaxation-only bounds. Reformulation must preserve the best objective value; a valid inequality holds for every original feasible solution. Section 2.3, p.4 distinguishes checking a feasible vector from validating a dual-bound or reformulation argument. Section 2.4, pp.4-5 proposes recording verified methods and failed attempts before reusing them. This report does not establish a SCIP or TECCL speedup.

OFFICIAL SKILL METHODS TO CONSIDER, ONLY WHEN THE SOURCE STRUCTURE MATCHES
https://llm4mip.github.io/skill/ (dual skill: dual-playbook.md; recent-dual-mechanisms.md, sections 2-3)
Prove tighter parameter-dependent Big-M bounds; eliminate exactly determined auxiliaries or duplicate rows; aggregate truly identical types while preserving integrality; strengthen bounded on/off relations with disaggregated hull constraints; add proved global capacity/cover/clique inequalities. A smaller model or stronger LP can still be slower. Compare build, solve and mapping costs under the fixed benchmark policy.

PROJECT ENGINEERING REQUIREMENTS (our integration policy)
Keep the original domain, objective sense/value/constant and all supported parameter branches. Limit file proposals to model.py and mapping.py, using the supplied exact edit or replacement format. Every candidate solution must lift to all original named variables; prove reverse representation or optimal-representative coverage as appropriate. Do not replace the production model with a relaxation, a restricted neighborhood, incomplete pattern pool or threshold-only certificate. Preserve complete exact search. Do not change SCIP settings, limits, gap, seeds or tolerances here. Numerical checks support validation but do not prove family-wide equivalence.

TECCL ALLGATHER CANDIDATE DIRECTIONS (our hypotheses; require derivation from supplied code)
Inspect intermediate demand_sat==next_epoch_buffer substitution, fixed source/switch buffers, and GPU-only max(outgoing)<=buffer elimination via per-edge implications. Reconstruct removed max auxiliaries and original selector variables exactly. Keep last-epoch arrivals, latency indexing, switch-copy/switch-to-GPU behavior, requested symmetry and every objective variant. For objective 1, inspect tighter summed-flow activation bounds; for objective 2, inspect exact Boolean all-demands-met linearization. PAPER remains -100*sum(demand rewards), with no new flow penalty. Never assume chunks/nodes are interchangeable from names alone, alter the supplied topology, or shrink the horizon. Use guarded parameter-dependent transformations with an unchanged fallback where hypotheses fail.

Evidence checklist for each proposed change: source rows/domains; parameter preconditions; both-direction or optimum-preservation argument; full original-variable mapping; objective identity; expected bottleneck effect; counterexample risks. Return approve=true, files=[] for a safe no-op. Source URLs and document names identify provenance only; their full contents are not automatically supplied. Use this reference and the supplied model source code to derive and explain each proof obligation. Do not request filesystem access.
"""
