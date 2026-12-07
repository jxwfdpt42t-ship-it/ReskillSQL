# Update-only experience memory

Memory assists Skill updates after an offline batch. It never supplies context to SQL generation, validation execution or final holdout execution.

## Stored evidence

A `skill_update` record contains the triggering intent/mechanism, original Skill and hash, hypothesis, selected section, modification method, measured validation changes, regression IDs, acceptance decision, source keys and run identity. Facts are stored under `observed_facts`; the LLM's explanation remains under `hypothesis`. Accepted, rejected and passed-but-unselected candidates retain distinct outcomes. Generation/infrastructure failures are preserved as artifacts but do not supply empirical rewards.

The SQLite `experiences` table stores ID, intent, bounded content, intent embedding and JSON metadata. The `feedback` table prevents duplicate credit events. Feedback insertion and all credited Q updates share a transaction. Whole evidence remains in metadata; retrieval content is bounded. Storage is not a separate optimizer.

Construction reuses the pinned MemRL trajectory, script and proceduralization builders. The default proceduralization builder joins an LLM summary with trajectory evidence. The adapter bounds the summarizer input and content; summarization failure falls back to labeled evidence. The summary must preserve observed outcomes, applicability, counterexamples and uncertainty.

## Recall and learning

1. Retrieve only historical update/validation records from the same database path/schema scope and embedding space.
2. Embed the current problem plus error mechanism and categories.
3. Filter by cosine similarity, retain the semantic candidate budget, then use MemRL's Q-first selector with similarity tie-break. Random exploration is disabled.
4. Globally rerank deduplicated hits across involved databases, and inject up to the count/character budget into the Skill optimizer.
5. Generate and validate all candidates while memory remains unchanged.
6. After selection, provide one shared update-level reward to the injected memories: +1 for a selected passing candidate, -1 when evaluated candidates are rejected. A round with no completed candidate validation gives no reward.
7. Store the evaluated candidates' update experiences.

`Q_new = Q_old + alpha * (reward - Q_old)`, with `gamma=0`. Q estimates usefulness under observed feedback; shared reward does not identify which individual memory caused an outcome. An initially failed experience can gain positive utility if its warning helps a later update.

Offline experiments isolate stores per arm/repeat. Utility is scoped by model and offline policy, allowing it to accumulate across Skill changes; evidence retains exact Skill hashes. The older adapter also supports Skill-specific utility contexts for legacy consumers.

Optional `memory_revisions` creates an LLM revision proposal after a configurable number of negative feedback events. `revision_proposals` stores the parent, proposed text, feedback basis and `proposed_unvalidated` status. Proposals are excluded from recall and do not automatically overwrite evidence.

## Configuration

| Setting | Default | Meaning |
|---|---:|---|
| `memory_similarity_threshold` | 0.5 | Cosine relevance filter |
| `memory_candidates` | 10 | Semantic candidate budget per query |
| `memory_top_k` | 3 | Maximum injected memories |
| `memory_context_chars` | 6000 | Injected content character budget |
| `memory_alpha` | 0.1 | Q update rate |
| `memory_build` | proceduralization | Trajectory, script or both |
| `memory_revisions` | false | Produce separate revision proposals |

Embedding model/endpoint/key use `TEXT2SQL_MEMORY_EMBEDDING_*`; numeric settings have CLI flags and corresponding environment variables in `.env.example`. Changes of embedding space are filtered rather than silently mixing vectors. Changing schema scope also excludes old records.

The retrieval implementation scans the local SQLite store and computes cosine similarity in Python. It is intended for a small research experience library. It does not implement TTL, semantic merging or staged expansion of full records.

See [vendored provenance](../text2sql_evolver/_vendor/memrl/README.md). This uses the upstream Q-first selector, not the paper's normalized similarity/Q mixture, and does not claim complete MemRL or MemP replication.
