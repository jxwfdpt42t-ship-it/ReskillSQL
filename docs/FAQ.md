# FAQ

**Is this an online service?** The supported project is an offline batch experiment. Older deployment modules are retained as historical code.

**Does SQL generation use Memory?** No. Memory is retrieved only while proposing a Skill update after a batch.

**What learns?** Versioned Skill instructions, historical update experiences and utility estimates. Model weights stay fixed.

**Is a rejected patch useful?** Its measured improvements, regressions and rejection reason can provide later counterevidence. It is labeled as rejected, not as a verified method.

**Does Pareto retention imply promotion?** No. Every promoted candidate must independently pass target-repair, regression, overall-gain and scope checks.

**Is this GEPA/MemRL/MemP replication?** It borrows their mechanisms and directly reuses a pinned MemRL subset. The exact selection and update policy is documented; full reproduction is not claimed.

**Are 66% and 71% verified results?** No matching reports were found in the local audit. Those claims and the 1,000-task / 5x3 protocol remain pending verification.
