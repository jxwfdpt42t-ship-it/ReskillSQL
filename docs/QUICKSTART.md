# Quickstart

Use the [README commands](../README.md#quick-start) and [configs/offline.json](../configs/offline.json).

1. Install with `uv sync --frozen --extra dev`.
2. Configure the model endpoint/key. Set `MODEL_NAME=gemini-2.5-flash` for the planned single-backbone experiment.
3. Convert BIRD with `text2sql-prepare-bird`, preserving original source IDs.
4. Build grouped splits with `text2sql-build-benchmark --input ... --output-dir ... --limit ...`.
5. Run `text2sql-offline` with update/validation/holdout paths and `--check-only` to verify isolation without API calls.
6. Choose `--arms baseline skill_only` without embeddings, or configure embeddings and include `skill_memory`.
7. Run with a new output directory; inspect `manifest.json`, batch decisions and final frozen evaluation.

No server, background worker, web UI or queue is needed. SQL generation never retrieves Memory. The offline command does not modify the source Skill.
