# Offline self-update evaluation protocol

## Split roles

| Split | Permitted use |
|---|---|
| update | Execute batches, diagnose failures, propose Skill hypotheses/candidates |
| validation | Compare current and candidate Skills, apply gates, produce historical development evidence |
| holdout | Final evaluation after all updates; no candidate generation, selection, tuning or Memory writes |

The builder groups original `source_id` values and normalized duplicate questions before splitting. Experiment startup checks cross-split overlap and duplicate task IDs before model calls. Preserve source IDs on all rewrites. `db_id` qualifies source identity. Schema identity and source checks are recorded; absent provenance cannot establish that arbitrary paraphrases are independent.

Provide enough real input tasks for a requested 1,000-task benchmark. A benchmark's total includes all three splits. A five-batch schedule at batch size 32 consumes at most 160 update tasks per repeat. Set `rounds=null` to process the whole update set once. The manifest records actual task IDs and counts; it does not label a smaller run as a full benchmark.

## Controlled arms

1. `baseline`: initial Skill throughout; no optimization or Memory.
2. `skill_only`: the same initial Skill, scoped updates and validation gates, without Memory.
3. `skill_memory`: identical optimizer/gates with historical update experience and Q feedback.

Each repeat and arm starts with a fresh Skill snapshot and empty memory database. Match model, temperature, database files, task order for each seed, query budgets, validation set and final scoring. Seed controls task ordering; provider randomness may remain. Multiple repeats measure this variation.

The default initial Skill is `skills/query-writing/baseline.md`, a generic manually specified workflow with no imported experiment rules. Historical `SKILL.md` and version files may have been tuned on previous BIRD slices. If supplying one with `--skill`, verify its training provenance separately; split checks cannot undo prior exposure embedded in instructions.

`skill_only` versus `skill_memory` measures Memory's contribution to the resulting Skill, since neither final SQL executor retrieves memories. Optional ablations: `memory_alpha=0` (frozen utility, similarity tie-break), `pareto=false` (same candidate budget and gates), `candidate_count=1`, or `memory_build=trajectory` (no learned summary). Change one factor at a time and use independent output directories. Do not tune these choices against final test results.

## Acceptance

For every candidate, freeze the target validation IDs from baseline failures intersecting the hypothesis categories. Require actual wrong-to-correct transitions on those IDs, a configured overall improvement, a regression count within budget, and successful scope checks. The default requires one target repair, positive overall gain and zero regressions. These are configurable starting points.

The Pareto pool uses common validation results in the current batch. Configurable dimensions default to accuracy, target repair fraction and retention. Every promoted candidate must pass the gate. Report all candidate outcomes, including retained frontier candidates that are rejected for promotion.

## Final scoring and denominators

The judge executes prediction and reference in SQLite read-only mode. Float values are rounded to six decimal places. Results are compared as ordered rows if reference SQL contains ORDER BY; otherwise as multisets, preserving duplicate counts and column order. This is a local BIRD-derived execution metric, not the official BIRD evaluator. ORDER BY detection remains heuristic, including nested clauses.

Reference execution errors/timeouts are `invalid_reference` and excluded from the accuracy denominator. Model failures and exhausted query budgets remain failures when the reference is valid. Report both the total sample count and valid-reference count. Missing databases fail preflight/evaluation rather than creating empty SQLite files.

After all arms/repeats finish updating, evaluate initial and final Skills on holdout. If their hashes are identical, reuse the initial evaluation. No Memory component is passed to the query loop. Record the Memory checksum before and after test evaluation and verify it is unchanged.

## Reports

Persist task trajectories, batch version transitions, hypotheses, scoped diffs, fixed target IDs, per-candidate validation, improvements/regressions, Memory recall/feedback and final results. Report accuracy per split, per-repeat results, mean and standard deviation, and failure counts for overlapping diagnostic categories (category counts need not sum to the number of failures).

Provider-reported cumulative input/output Tokens include query attempts, routing, hypotheses, candidate generation and memory summaries. Embedding calls/Tokens are reported separately. Unknown usage is explicitly counted. Wall time includes tool execution, generation retries, judging and learning; there are no human waits. Do not infer monetary cost from Token counts without a stated price schedule.

The historical 1,000-task / 5x3 / 66% / 71% statements are pending verification; see [audit](OFFLINE_MIGRATION.md).
