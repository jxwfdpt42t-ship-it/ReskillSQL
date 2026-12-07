# Architecture

ReskillSQL is an offline batch experiment. Its active entry point is `text2sql_evolver.offline.cli` (`text2sql-offline` / `text2sql-evolve`).

```text
Update split + fixed Skill
  -> Query Loop: inspect schema / execute read-only SQL / final answer
  -> execute gold separately; record result equivalence and diagnostic clues
  -> LLM repair routing, independent support check
  -> update-only Memory recall
  -> hypothesis (mechanism, scope, intended repairs, regression risks)
  -> scoped candidate Skill(s)
  -> paired current/candidate validation
  -> target repair, regression budget, overall gain, scope gates
  -> optional Pareto frontier and deterministic selection
  -> accepted snapshot or retained current snapshot
  -> update experience extraction and Q feedback
  -> next update batch

All training arms/repeats complete -> frozen initial/final holdout evaluation.
```

The query loop has no Memory or optimizer reference. It receives only the problem, schema, evidence and Skill. Gold SQL first enters the separate judge after generation. The model chooses schema/SQL tools; the program executes them with read-only access, bounded time and result previews. Only a `final` action submits an answer. Budget exhaustion retains the trace and is a failed task when its reference is valid.

The optimizer receives the current Skill, compact failed trajectories, correct contrasts and historical update evidence. Its hypothesis selects one Markdown section. The program applies a section replacement and proves text outside that span did not change. Candidate code never mutates the source Skill file.

Every batch has `current_skill.md`, candidate artifacts and `active_after.md`. The next batch uses the selected string, with a hash checked on every task. Each experimental arm/repeat owns its own output directory and SQLite memory database.

Candidate retention and promotion are separate. A non-dominated candidate can still fail the regression or target-repair gate. No candidate is accepted solely for a higher aggregate accuracy. Target IDs are fixed from the current Skill's validation failures before scoring the candidate.

See [migration audit](OFFLINE_MIGRATION.md) for code ownership and [protocol](BENCHMARK_PROTOCOL.md) for data boundaries. `runtime/`, `agent.py`, `core/orchestrator.py` and older replay commands remain legacy paths outside this experiment.
