# ReskillSQL

**Offline Text-to-SQL Skill evolution with update-only experience memory.**

ReskillSQL runs a batch of SQL tasks with a fixed Skill, diagnoses failed execution trajectories, proposes scoped Skill changes, and validates candidates before the next batch. Historical update experiences help the optimizer formulate later changes. Model weights stay fixed.

[Architecture](docs/ARCHITECTURE.md) · [Memory](docs/MEMORY.md) · [Evaluation protocol](docs/BENCHMARK_PROTOCOL.md) · [Configuration](configs/offline.json) · [Implementation audit](docs/OFFLINE_MIGRATION.md)

## Execution boundary

```text
Current Skill snapshot + update batch
  -> bounded Query Loop (schema / execute_sql / final)
  -> execution-result judge and complete task records
  -> multi-label SQL clues + LLM repair routing
  -> supported failure mechanism
  -> retrieve historical update experiences
  -> testable hypothesis + one editable Skill section
  -> one or more candidate Skills
  -> current/candidate validation on the same tasks
  -> target repair + regression + overall gain + scope gates
  -> optional batch-local Pareto selection
  -> accept candidate or retain current Skill
  -> summarize update evidence and update memory utility
  -> next batch

After ALL updates and repeats: frozen initial/final Skill evaluation on holdout.
```

- SQL generation never retrieves Memory or runs candidate selection.
- Memory is consulted only after a batch, while updating Skill.
- Gold SQL is available to the evaluator and offline update analysis, not the SQL-generating agent.
- Each batch uses an explicit immutable Skill string and content hash.
- Every arm/repeat starts from the same initial Skill and a fresh memory store.
- The CLI defaults to the generic [baseline Skill](skills/query-writing/baseline.md). Use `--skill` for an explicitly chosen initial version; historically tuned Skills need separate provenance checks.
- The source Skill file is never overwritten by an experiment. Candidates and accepted snapshots live under its output directory.

## What is implemented

**Trajectory-driven updates.** The query loop can inspect schema, execute read-only SQL, repair using tool feedback, and submit a final query. Diagnosis combines execution feedback, heuristic SQL differences and LLM reasoning. It supports all 11 diagnostic categories, including multiple categories per task. Structural differences are clues; execution-result comparison determines correctness.

**Scoped candidates.** The optimizer sees current Skill text, failed and successful examples, retrieved experience, and acceptance requirements. It first produces a hypothesis describing the failure mechanism, target section, expected benefits and regression risks. Candidates replace that section only. Programmatic scope checks preserve all other sections, including safety instructions.

**Explicit acceptance.** Candidates need actual repairs on fixed target task IDs, sufficient overall gain and an allowed regression count. A change in error label is not a repair. Optional Pareto retention uses configured dimensions such as accuracy, target repair rate and retention. Retention in the candidate pool does not authorize promotion. Ties use accuracy, target gain, retention, edit size, then candidate ID.

**Experience learning.** Accepted, rejected and passed-but-unselected updates can create memories. Each record separates measured results from the modification hypothesis. Semantic retrieval is followed by Q-first selection with similarity as a tie-break. Shared validation feedback updates the selected memories' utility once per update decision. Optional content revision produces a separate, unvalidated proposal rather than silently replacing evidence.

## Quick start

```bash
uv sync --frozen --extra dev
export GEMINI_API_KEY='<key>'
export MODEL_NAME='gemini-2.5-flash'

# Only required for the skill_memory arm; choose an embeddings-compatible provider.
export TEXT2SQL_MEMORY_EMBEDDING_MODEL='<embedding-model>'
export TEXT2SQL_MEMORY_EMBEDDING_BASE_URL='<embedding-endpoint>'
export TEXT2SQL_MEMORY_EMBEDDING_API_KEY='<embedding-key>'
```

Prepare official BIRD data locally, then build source-grouped splits:

```bash
uv run text2sql-prepare-bird \
  --input /path/to/bird/dev.json --bird-root /path/to/bird \
  --output data/bird_prepared.jsonl

uv run text2sql-build-benchmark \
  --input data/bird_prepared.jsonl --limit 1000 \
  --output-dir data/self_update/offline_1000 --seed 42
```

The builder requires at least the requested number of source rows. It never duplicates tasks to meet the requested count. All selected derivatives of one source are placed in the same split. Preserve `source_id` when adding paraphrases. The evaluator separately identifies invalid reference SQL.

Validate configuration and split isolation without model calls:

```bash
uv run text2sql-offline \
  --update data/self_update/offline_1000/update.jsonl \
  --validation data/self_update/offline_1000/validation.jsonl \
  --holdout data/self_update/offline_1000/holdout.jsonl \
  --config configs/offline.json --output-dir reports/offline-run --check-only
```

Run three experimental arms with five consecutive batches and three independent repeats:

```bash
uv run text2sql-offline \
  --update data/self_update/offline_1000/update.jsonl \
  --validation data/self_update/offline_1000/validation.jsonl \
  --holdout data/self_update/offline_1000/holdout.jsonl \
  --config configs/offline.json --output-dir reports/offline-run \
  --batch-size 32 --rounds 5 --repeats 3 --seed 42
```

`text2sql-evolve` is an alias for this offline entry point. Output directories must be new. Five batches of 32 consume up to **160 update tasks per repeat**, not 1,000 update tasks. The benchmark size includes all three splits. Set `rounds` to `null` in the JSON configuration to consume the entire update split once.

Without an embedding provider, run `--arms baseline skill_only`. `--arms skill_only skill_memory` isolates the incremental effect of update-time memory. See [protocol](docs/BENCHMARK_PROTOCOL.md) for controlled ablations.

## Configuration and artifacts

[configs/offline.json](configs/offline.json) exposes batch size, repeats, task budgets, route confidence, independent support count, candidate count, edit budget, all acceptance thresholds, Pareto dimensions and optional memory revision proposals. These defaults are starting configurations, not empirically optimal thresholds.

Memory embedding model/endpoint, similarity threshold, semantic candidate count, injected count, Q learning rate and context budget are configurable through CLI options or `.env.example`. Experiments use an isolated Q context per model/offline policy while preserving exact source Skill hashes in memory provenance.

```text
reports/<experiment>/
  manifest.json                 # code/config/data hashes, splits, aggregate metrics
  model_calls.json              # provider-reported chat usage and call durations
  initial_skill.md
  repeat-01/<arm>/
    memory.sqlite               # only for skill_memory
    memory_usage/               # embedding request/usage logs
    batch-001/
      current_skill.md          # fixed for this batch
      trajectories.json         # tools, SQL, results, categories and routes
      evidence_packet.json
      hypothesis.json
      candidate-01/             # Skill, diff, proposal and validation reports
      state.json                # decisions, gates, recalls, feedback, versions
      active_after.md
    final_skill.md
    holdout_initial/
    holdout_final/              # reused initial results if Skill is unchanged
    result.json
```

## Evaluation status

The implementation supports the three arms **original Skill**, **Skill updates**, and **Skill updates with Memory**, continuous batches and independent repeats. Final test evaluation does not retrieve or mutate Memory and cannot select a Skill.

The earlier claims of a **1,000-task benchmark, five rounds × three repeats, 66% Skill-only accuracy and 71% with Memory are pending verification**. The local audit found 500 MiniDev source rows (498 unique records) and historical fixed-pair three-slice reports, not a matching experiment establishing those claims. No accuracy claim is made from deterministic tests. See [audit](docs/OFFLINE_MIGRATION.md).

Reports record the valid-reference denominator, invalid references, target fixes, regressions, accepted/rejected candidates, Skill hashes, recalls, feedback, cumulative chat/embedding usage and wall time. Missing provider token usage is marked as missing. The execution metric is a documented local protocol, not the official BIRD leaderboard score.

## Design references

- [GEPA](https://github.com/gepa-ai/gepa): execution-feedback-driven instruction evolution and candidate diversity. This implementation uses scoped section edits and an optional batch-local Pareto pool; it is not a full GEPA reproduction.
- [MemRL](https://github.com/MemTensor/MemRL): reusable experiences and utility feedback. A pinned subset of its builders, embedding interfaces, selector and Q updater is included with its [license and provenance](text2sql_evolver/_vendor/memrl/README.md). The project's policy is cosine filtering followed by Q-first ranking, not the paper's normalized weighted formula.
- MemP-style procedural experience construction is represented by the vendored trajectory/script/proceduralization builders; no separate full MemP reproduction is claimed.

## Development

```bash
uv run --extra dev pytest -q
```

Tests cover tool feedback, gold isolation, multi-label diagnosis, source leakage, scope enforcement, regression gates, Pareto tradeoffs, rejected-patch learning, independent repeats and frozen holdout. No model credentials are needed for these tests.

The older DeepAgents demo, replay utilities, single-round orchestrator and serving runtime remain as legacy code for reference and regression coverage. They are outside the current offline protocol; serving/interactive commands are no longer advertised console entry points. The supported path is `text2sql_evolver/offline/`. Credentials, official datasets, memory databases and generated experiment reports remain local and ignored by Git.
