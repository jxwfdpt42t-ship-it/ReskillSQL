# Offline design audit and migration

Audit date: 2026-12-07. This describes the repository inspected before the offline migration and the supported implementation after it.

## Already available and reused

- Read-only SQLite execution, timeout handling and execution-result judging: `judge.py`.
- Eleven diagnostic categories and reusable SQL feature helpers: `sql_analyzer.py`.
- Failure stores and structured optimizer evidence: `failure_store.py`, `editors/patch_generator.py`.
- Skill generation, versioning and legacy validation infrastructure, retained for historical tests.
- Pinned MemRL builders, embeddings, value selector and Q updater: `_vendor/memrl/`.
- SQLite experience/feedback persistence with transactional idempotence: `memory/experience_store.py`.
- BIRD input conversion, local datasets and legacy replay/live comparison utilities.

## Conflicts found

- Memory was injected into normal SQL generation. The shared LLM runner now never retrieves Memory; the new query loop has no memory dependency.
- SQL diagnosis returned one primary category. The offline analyzer accumulates multiple diagnostic clues; LLM routing can add semantic categories with separate attribution.
- Legacy promotion could accept above the regression budget and count a change of failure label as target improvement. Both were corrected; the new gate compares fixed target IDs and enforces all configured conditions.
- Generated patches lacked current Skill text and a bounded edit scope. New hypothesis/candidate prompts include both; only one agreed Markdown section can change.
- Legacy learned-section cleanup could remove later sections. Cleanup now preserves following sections; the offline editor uses exact section spans.
- Existing multi-round summaries compared a fixed old/new pair across slices. The new runner carries each accepted Skill into the following batch.
- Serving/background jobs and a 2x2 inference-memory experiment were presented as primary paths. The supported design is now offline with three arms; deployment code is historical.

## Added implementation

| File | Responsibility |
|---|---|
| `offline/config.py` | Validated experiment, budget, scope, gate and Pareto configuration |
| `offline/cli.py` | Supported offline command and no-API preflight |
| `offline/execution.py` | Query Loop, tools, complete task records, gold separation and accuracy denominator |
| `offline/updates.py` | Semantic routing, supported mechanism selection, evidence/hypothesis/candidates, scope checks, acceptance and Pareto |
| `offline/memory.py` | Update-only recall, global reranking, post-decision evidence/Q feedback and optional revision proposals |
| `offline/experiment.py` | Isolated arms/repeats, consecutive batches, persistent artifacts and final frozen test phase |
| `offline/data.py` | Source-grouped splits, normalized-question overlap checks and benchmark builder |
| `llm.py` | Nested provider-usage accounting and bounded provider requests |
| `tests/test_offline_experiment.py` | Offline end-to-end behavior and boundary tests with deterministic fixtures |

## Experimental claim audit

| Previous claim | Evidence located | Status |
|---|---|---|
| 1,000-task benchmark | `data/bird_minidev_full_cli.jsonl` has 500 rows; the official MiniDev source has 498 unique records after removing two exact duplicates | Pending verification; builder requires sufficient genuine input rows |
| Five continuous rounds, three independent repeats | Historical `multiround_self_update_full_live_summary_20260719.json` reports three slices of fixed-version comparisons | Pending verification; new runner supports the requested schedule |
| Skill-only accuracy 66% | No matching isolated-arm experiment report found | Pending verification |
| Skill + Memory accuracy 71% | No report with a learned Memory arm found in the local audit | Pending verification |

Historical reports remain local, ignored artifacts. Test fixture outcomes establish software behavior, not model effectiveness.

## Implementation choices

- One supported failure mechanism is optimized per batch; support is counted by distinct database/source pairs.
- Route confidence is an LLM score, not a calibrated probability. It is a configurable filter alongside independent support.
- Candidate scope is a single existing section or a new `Learned Update Rules` section. Safety sections cannot be selected. Text outside the span is preserved byte-for-byte; semantic overgeneralization is checked through validation.
- Pareto dimensions default to overall accuracy, target repair rate and retention, evaluated on the same batch's fixed validation cohort. The frontier is batch-local; stale scores are not compared across changed baselines. Accepted candidates are selected deterministically from the frontier. Eleven error categories are not eleven automatic objectives.
- Each arm/repeat starts fresh. Candidate generation never receives holdout content or validation answer rows. Validation feedback can enter Memory for subsequent updates, as development evidence.
- The CLI uses a generic initial `baseline.md`; existing learned Skill versions are not silently treated as clean baselines.
- Memory Q shares the update decision's feedback across injected memories. Exact Skill hashes are retained, while Q is scoped to the isolated experiment's model/policy so utility can accumulate after an accepted update.
- Optional memory revisions are proposals stored separately with `proposed_unvalidated`; they never replace active memory automatically.
- Source checks use original IDs and normalized questions. Paraphrases need preserved source lineage; the system cannot infer arbitrary missing ancestry.
- No paid model experiment is implied by this migration. Accuracy, stability, confidence calibration and optimal thresholds require actual provider-backed runs.

## Local data smoke check

The official MiniDev conversion contained 500 raw rows and two exact duplicates. The source-grouped builder produced 498 unique records: 299 update, 100 validation and 99 holdout. Duplicate records are removed before checking the requested count. This verifies preparation and split isolation, not model accuracy.

## Verification

- Original repository baseline: 77 tests passed.
- Final suite: 93 tests passed, including bounded tool feedback, no gold/Memory in generation, multi-label clues, source leakage, scoped edits, fixed-ID target repairs, regression budgets, Pareto tradeoffs, rejected-update reuse, isolated repeats, frozen holdout, unvalidated memory revisions, duplicate-record handling and generic baseline selection.
- The offline CLI help/configuration entry points and dependency lock check passed.
- Tests use deterministic model/embedding fixtures and temporary SQLite databases. No provider-backed accuracy experiment was run; performance claims remain pending verification.
