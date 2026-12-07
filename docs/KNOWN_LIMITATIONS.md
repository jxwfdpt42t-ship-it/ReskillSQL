# Current boundaries

- SQL structure diagnostics use heuristics, not a complete Spider AST or semantic equivalence proof. Execution feedback determines correctness; LLM repair attribution remains a hypothesis.
- The local result comparator is documented in the protocol and is not identical to official BIRD scoring. Database mutations between evaluations are outside the fixed-snapshot experiment assumption.
- One mechanism and one Skill section are selected per batch. A scoped textual edit can still overgeneralize; development validation checks that effect.
- Repeated development validation can overfit. Freeze the final protocol and reserve holdout for reporting after all updates.
- The candidate frontier is local to one batch, not GEPA's full cross-generation population. The project borrows reflective search and Pareto concepts.
- Memory retrieval is limited to the same database path/schema hash. Q shares update-level feedback and does not establish individual causal credit.
- Memory summary input/content budgets may truncate evidence. Full evidence remains stored; staged retrieval is not implemented.
- Memory revision proposals are unvalidated and excluded from retrieval. No automatic activation, TTL or semantic merge is implemented.
- The runner starts fresh experiments; it preserves interrupted artifacts but does not automatically resume a partly completed provider run.
- Request and SQL timeouts bound synchronous calls. Token-budget estimates are used before requests, with provider usage recorded afterward; provider tokenization can differ from the estimate.
- Paid model experiments are still needed to establish accuracy gains, threshold calibration and optimal budgets. The prior 1,000-task / 5x3 / 66% / 71% claims remain unverified.
