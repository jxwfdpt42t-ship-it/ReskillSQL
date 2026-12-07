# Reproducibility

Use the locked dependencies (`uv sync --frozen --extra dev`) and the offline CLI. Archive the output manifest, immutable Skill snapshots, candidate diffs and dataset manifests with the experiment.

The manifest records the code revision, dirty-worktree flag, model name, generation temperature, task order seed, budgets, gate configuration, Memory configuration, dataset file hashes and Skill hashes. Pin provider model versions when available; the call log also records provider-returned model names. Store actual input/output usage, including missing-usage flags, rather than deriving tokens from Skill length.

Keep database snapshots fixed. Preserve source IDs for derivatives and verify cross-split separation before execution. Update and validation are development data. Never use holdout results to select candidates or choose the final configuration.

Each arm/repeat has isolated state and starts from the same initial Skill. All update runs finish before final holdout execution. A new run requires a new output directory; archived partial runs are not silently resumed.

Raw datasets, database files, memories and generated reports are local artifacts. Credentials must remain outside committed files. Public claims should identify a report and the exact protocol that produced it.
