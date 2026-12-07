# Offline protocol migration

- Added bounded tool-use Query Loop, multi-label diagnosis, scoped hypotheses/candidates, hard regression gates and optional Pareto selection.
- Added update-only MemRL experience learning, independent arms/repeats, source-grouped BIRD splits and frozen final evaluation.
- Added provider usage accounting and marked unsupported historical performance claims pending verification.
- Retained legacy code with explicit historical documentation; removed serving/interactive console entries from the supported workflow.

# Changelog

All notable changes to ReskillSQL will be tracked in this file.

## 0.1.0 - 2026-08-31

- Initial public release of the self-reskilling Text-to-SQL agent.
- Added inner Text-to-SQL runner, SQL-aware evolver, skill versioning, validation gate, and regression memory.
- Added BIRD MiniDev live comparison, replay diagnostics, and generated self-update transfer benchmark documentation.
- Added deterministic demo commands and tests for the core benchmark and reskilling infrastructure.
