"""Sequential offline experiments with isolated repeats, arms, and batch snapshots."""
from dataclasses import asdict, replace
import difflib
import json
from pathlib import Path
import random
import statistics
import subprocess
import time

from text2sql_evolver.llm import track_usage, usage_summary
from text2sql_evolver.memory.memrl import MemRLMemory, require_learning_source
from text2sql_evolver.utils.paths import resolve_database_path
from .data import check_splits
from .execution import QueryLoop, metrics, fingerprint
from .memory import recall, learn_update
from .updates import UpdateProposer, gate, pareto_front


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    temporary.replace(path)


def checksum(path):
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def embedding_usage(directory, memory):
    if not memory:
        return None
    path = directory / "memory_usage" / "token_usage.jsonl"
    logs = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    tokens = [(r.get("usage") or {}).get("prompt_tokens", (r.get("usage") or {}).get("input_tokens")) for r in logs]
    return {"embedding_batches": len(memory.embedding_events), "provider_requests": len(logs),
            "failed_requests": sum(bool(r.get("error")) for r in logs),
            "input_tokens": sum(t or 0 for t in tokens), "calls_without_usage": sum(t is None for t in tokens),
            "usage_log_missing": bool(memory.embedding_events) and not logs,
            "seconds": sum(e["seconds"] for e in memory.embedding_events), "usage_log": str(path)}


class OfflineExperiment:
    def __init__(self, settings, config, *, loop=None, proposer=None, memory_factory=None):
        self.settings, self.config = settings, config
        self.loop = loop or QueryLoop(settings, config)
        self.proposer = proposer or UpdateProposer(settings, config)
        self.memory_factory = memory_factory or MemRLMemory

    def evaluate(self, examples, skill, directory, role):
        rows = []
        directory.mkdir(parents=True, exist_ok=True)
        for i, example in enumerate(examples):
            row = self.loop.run(example, skill)
            if row["skill_hash"] != fingerprint(skill):
                raise RuntimeError("Task ran with an unexpected Skill version")
            if row.get("retrieved_memories"):
                raise RuntimeError("SQL evaluation must not retrieve memory")
            row["dataset_role"] = role
            rows.append(row)
            save(directory / f"task-{i:05d}.json", row)
        save(directory / "metrics.json", metrics(rows))
        return rows

    def run(self, splits, output_dir, *, dataset_paths=None):
        cfg = self.config
        split_info = check_splits(splits)  # before any LLM, including overlap in rewrites
        if set(splits) != {"update", "validation", "holdout"}:
            raise ValueError("Exactly update, validation and holdout are required")
        for role in ("update", "validation"):
            require_learning_source(role, str((dataset_paths or {}).get(role, role + ".jsonl")))
        database_files = sorted({resolve_database_path(e.db_path, self.settings.database_path).resolve()
                                 for examples in splits.values() for e in examples})
        for path in database_files:
            if not path.is_file():
                raise FileNotFoundError(f"Database missing before experiment: {path}")
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=False)
        initial_skill = self.settings.query_skill_path.read_text(encoding="utf-8")
        (output_dir / "initial_skill.md").write_text(initial_skill)
        initial_hash = fingerprint(initial_skill)
        try:
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.settings.project_root, text=True).strip()
            dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=self.settings.project_root, text=True))
        except (OSError, subprocess.CalledProcessError):
            revision, dirty = "unknown", None
        manifest = {"config": asdict(cfg), "model": self.settings.model_name, "temperature": 0,
                    "model_seed": "not supplied to provider; seed controls task order",
                    "model_timeout_seconds": self.settings.model_timeout_seconds, "model_retries": self.settings.model_retries,
                    "git_revision": revision, "dirty_worktree": dirty, "initial_skill_hash": initial_hash,
                    "splits": split_info, "dataset_files": {
                        k: {"path": str(p), "sha256": checksum(Path(p))} for k, p in (dataset_paths or {}).items()},
                    "database_files": [{"path": str(p), "size_bytes": p.stat().st_size, "sha256": checksum(p)} for p in database_files],
                    "memory_config": {k: v for k, v in asdict(self.settings).items()
                        if k.startswith("memory_") and k not in {"memory_path", "memory_mode", "memory_inference"}} | {"memory_utility_scope": "experiment"},
                    "memory_utility_scope": "experiment (model + offline policy), provenance retains exact Skill hashes",
                    "memory_selection": "cosine threshold/top candidates, then Q-first and similarity tie-break",
                    "evaluation": "read-only SQLite; floats rounded to 6 decimals; multiset equality unless gold contains ORDER BY",
                    "time_scope": "wall time includes model calls, tools, retries, judging and learning; no human waits",
                    "token_scope": "cumulative provider input/output usage; missing usage counted explicitly; embedding logs separate",
                    "holdout_policy": "only after every arm/repeat has finished updating; no memory retrieval or writes",
                    "status": "running"}
        save(output_dir / "manifest.json", manifest)
        started = time.monotonic()
        results = []
        with track_usage() as experiment_usage:
            for repeat in range(cfg.repeats):
                seed = cfg.seed + repeat
                order = list(splits["update"])
                if cfg.shuffle:
                    random.Random(seed).shuffle(order)
                for arm in cfg.arms:
                    directory = output_dir / f"repeat-{repeat + 1:02d}" / arm
                    directory.mkdir(parents=True)
                    self.proposer.settings = replace(self.settings, reports_dir=directory)
                    results.append(self._run_arm(arm, seed, order, splits["validation"], initial_skill, directory))
            # No holdout result exists while any update or selection is still pending.
            for result in results:
                directory = Path(result["directory"])
                skill = (directory / "final_skill.md").read_text()
                if fingerprint(skill) != result["final_skill_hash"]:
                    raise RuntimeError("Final Skill changed after optimization")
                memory_path = directory / "memory.sqlite"
                memory_before = checksum(memory_path) if memory_path.exists() else None
                with track_usage() as events:
                    before = self.evaluate(splits["holdout"], initial_skill, directory / "holdout_initial", "holdout")
                    after = before if result["final_skill_hash"] == initial_hash else self.evaluate(
                        splits["holdout"], skill, directory / "holdout_final", "holdout")
                result["holdout"] = {"before": metrics(before), "after": metrics(after),
                                     "usage": usage_summary(events), "frozen_skill_hash": fingerprint(skill),
                                     "memory_checksum_before": memory_before,
                                     "memory_checksum_after": checksum(memory_path) if memory_path.exists() else None}
                if result["holdout"]["memory_checksum_before"] != result["holdout"]["memory_checksum_after"]:
                    raise RuntimeError("Holdout mutated memory")
                save(directory / "result.json", result)
        aggregate = {}
        for arm in cfg.arms:
            values = [r["holdout"]["after"]["accuracy"] for r in results if r["arm"] == arm and r["holdout"]["after"]["accuracy"] is not None]
            aggregate[arm] = {"repeats": len(values), "mean_accuracy": statistics.mean(values) if values else None,
                              "std_accuracy": statistics.stdev(values) if len(values) > 1 else None}
        manifest.update(status="complete", elapsed_seconds=time.monotonic() - started,
                        usage=usage_summary(experiment_usage), results=results, aggregate=aggregate)
        embeddings = [r["embedding"] for r in results if r["embedding"]]
        manifest["embedding_usage"] = {k: sum(e[k] for e in embeddings) for k in
            ("provider_requests", "failed_requests", "input_tokens", "calls_without_usage", "seconds")}
        manifest["embedding_usage"]["any_usage_log_missing"] = any(e["usage_log_missing"] for e in embeddings)
        save(output_dir / "model_calls.json", experiment_usage)
        save(output_dir / "manifest.json", manifest)
        return manifest

    def _run_arm(self, arm, seed, order, validation, skill, directory):
        cfg = self.config
        memory = None
        if arm == "skill_memory":
            memory = self.memory_factory(replace(self.settings, memory_mode="learn", memory_inference=False,
                memory_utility_scope="experiment", memory_path=directory / "memory.sqlite", reports_dir=directory))
        initial = skill
        batches = [order[i:i + cfg.batch_size] for i in range(0, len(order), cfg.batch_size)]
        if cfg.rounds is not None:
            batches = batches[:cfg.rounds]
        history = []
        started = time.monotonic()
        with track_usage() as events:
            for index, examples in enumerate(batches, 1):
                batch_dir = directory / f"batch-{index:03d}"
                batch_dir.mkdir()
                (batch_dir / "current_skill.md").write_text(skill)
                status = {"batch": index, "state": "executing", "skill_before": fingerprint(skill),
                          "task_ids": [e.id for e in examples], "seed": seed, "candidates": []}
                save(batch_dir / "state.json", status)
                batch_started = time.monotonic()
                with track_usage() as batch_usage:
                    rows = self.evaluate(examples, skill, batch_dir / "update", "update")
                    status["update_metrics"] = metrics(rows)
                    if arm != "baseline":
                        try:
                            skill = self._update(rows, validation, skill, memory, batch_dir, status)
                        except Exception as exc:
                            # No active file was edited: candidate failure retains the current snapshot.
                            status.update(decision="retained", error={"type": type(exc).__name__, "message": str(exc)[:1000]})
                    else:
                        status["decision"] = "baseline_frozen"
                    save(batch_dir / "trajectories.json", rows)
                status.update(state="complete", skill_after=fingerprint(skill), usage=usage_summary(batch_usage),
                              elapsed_seconds=time.monotonic() - batch_started)
                (batch_dir / "active_after.md").write_text(skill)
                save(batch_dir / "state.json", status)
                history.append(status)
        (directory / "final_skill.md").write_text(skill)
        result = {"arm": arm, "seed": seed, "directory": str(directory.resolve()), "rounds": len(history),
                  "initial_skill_hash": fingerprint(initial), "final_skill_hash": fingerprint(skill),
                  "update_task_count": sum(len(b["task_ids"]) for b in history),
                  "batches": history, "usage": usage_summary(events), "elapsed_seconds": time.monotonic() - started,
                  "embedding": embedding_usage(directory, memory)}
        save(directory / "result.json", result)
        return result

    def _update(self, rows, validation, skill, memory, directory, status):
        cfg = self.config
        status["state"] = "diagnosing"
        save(directory / "state.json", status)
        failures = self.proposer.diagnose(rows, skill)
        group = self.proposer.supported_group(failures)
        if not group:
            status["decision"] = "insufficient_supported_skill_failures"
            return skill
        recalled = recall(memory, group, skill)
        status["memory_recall"] = recalled
        packet = self.proposer.evidence_packet(rows, group, skill, recalled)
        save(directory / "evidence_packet.json", packet)
        plan = self.proposer.hypothesis(packet)
        save(directory / "hypothesis.json", plan)
        # Validation informs acceptance, but its gold/rows are never sent to candidate generation.
        before = self.evaluate(validation, skill, directory / "validation_current", "validation")
        if any(r.get("stop_reason") == "model_error" for r in before):
            raise RuntimeError("Baseline validation interrupted by model API errors")
        target_ids = [r["id"] for r in before if r["correct"] is False and set(r["categories"]) & set(plan["categories"])]
        status.update(state="evaluating_candidates", target_ids=target_ids)
        previous, candidates = [], []
        for i in range(cfg.candidate_count):
            candidate_id = f"candidate-{i + 1:02d}"
            cdir = directory / candidate_id
            cdir.mkdir()
            try:
                candidate = self.proposer.candidate(packet, plan, i, previous)
                candidate["id"] = candidate_id
                previous.append({"method": candidate["method"], "section_text": candidate["section_text"]})
                (cdir / "skill.md").write_text(candidate["skill"])
                (cdir / "change.diff").write_text("".join(difflib.unified_diff(
                    skill.splitlines(True), candidate["skill"].splitlines(True), fromfile="current_skill", tofile=candidate_id)))
                save(cdir / "proposal.json", candidate)
                after = self.evaluate(validation, candidate["skill"], cdir / "validation", "validation")
                if any(r.get("stop_reason") == "model_error" for r in after):
                    raise RuntimeError("Candidate validation interrupted by model API errors")
                candidate["gate"] = gate(before, after, target_ids, candidate["scope_check"]["outside_scope_unchanged"], cfg)
                candidate["gate"]["brevity"] = -candidate["scope_check"]["changed_words"]
                candidate["validation_completed"] = "accuracy" in candidate["gate"] and candidate["gate"]["denominator"] > 0
                candidate["validation_changes"] = [{"id": a["id"], "before": b, "after": a}
                    for b, a in zip(before, after) if b["correct"] != a["correct"]]
                candidates.append(candidate)
                save(cdir / "result.json", candidate)
            except Exception as exc:
                error = {"id": candidate_id, "validation_completed": False,
                         "error": {"type": type(exc).__name__, "message": str(exc)[:1000]}}
                save(cdir / "result.json", error)
                status["candidates"].append(error)
        comparable = [c for c in candidates if "accuracy" in c["gate"]]
        front = pareto_front(comparable, cfg.pareto_dimensions) if cfg.pareto else comparable
        eligible = [c for c in front if c["gate"]["accepted"]]
        selected = sorted(eligible, key=lambda c: (-c["gate"]["accuracy"], -c["gate"]["target_gain"],
                         -c["gate"]["retention"], -c["gate"]["brevity"], c["id"]))
        chosen = selected[0] if selected else None
        for c in candidates:
            status["candidates"].append({"id": c["id"], "gate": c["gate"],
                "skill_hash": c["scope_check"]["after_hash"], "pareto_retained": c in front})
        status.update(decision="accepted" if chosen else "retained", selected_candidate=chosen["id"] if chosen else None,
                      pareto_front=[c["id"] for c in front], hypothesis=plan)
        # Commit the decision before learning; a memory failure cannot silently revert the chosen Skill.
        active = chosen["skill"] if chosen else skill
        (directory / "active_after.md").write_text(active)
        save(directory / "state.json", status)
        try:
            status["memory_learning"] = learn_update(memory, group=group, validation=before, skill=skill, plan=plan,
                candidates=candidates, chosen_id=chosen["id"] if chosen else None, recalled=recalled,
                event_id=str(directory.resolve()), config=cfg)
        except Exception as exc:
            status["memory_learning_error"] = {"type": type(exc).__name__, "message": str(exc)[:1000]}
        return active
