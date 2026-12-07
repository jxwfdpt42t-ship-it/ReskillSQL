from dataclasses import asdict, fields, replace
import argparse
import json
from pathlib import Path

from text2sql_evolver.config import load_settings
from text2sql_evolver.dataset import load_jsonl
from .config import ExperimentConfig
from .experiment import OfflineExperiment


def main():
    parser = argparse.ArgumentParser(description="ReskillSQL offline batch evolution and frozen final evaluation")
    parser.add_argument("--update", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--holdout", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory; each arm/repeat gets isolated Skill and Memory")
    parser.add_argument("--config", type=Path, help="JSON ExperimentConfig, including gate/budget/Pareto settings")
    parser.add_argument("--skill", type=Path)
    parser.add_argument("--batch-size", type=int)
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--repeats", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--arms", nargs="+", choices=["baseline", "skill_only", "skill_memory"])
    parser.add_argument("--model")
    parser.add_argument("--embedding-model")
    parser.add_argument("--embedding-base-url")
    parser.add_argument("--memory-build", choices=["trajectory", "script", "proceduralization"])
    parser.add_argument("--memory-similarity-threshold", type=float)
    parser.add_argument("--memory-candidates", type=int)
    parser.add_argument("--memory-top-k", type=int)
    parser.add_argument("--memory-alpha", type=float)
    parser.add_argument("--memory-context-chars", type=int)
    parser.add_argument("--check-only", action="store_true", help="Validate config and split provenance without model calls")
    args = parser.parse_args()
    options = json.loads(args.config.read_text()) if args.config else {}
    for key in ("batch_size", "rounds", "repeats", "seed", "arms"):
        if getattr(args, key) is not None:
            options[key] = getattr(args, key)
    unknown = set(options) - {f.name for f in fields(ExperimentConfig)}
    if unknown:
        parser.error(f"Unknown configuration keys: {sorted(unknown)}")
    for key in ("arms", "pareto_dimensions"):
        if key in options:
            options[key] = tuple(options[key])
    config = ExperimentConfig(**options)
    settings = load_settings()
    # Do not initialize controlled experiments from a historically tuned Skill.
    settings = replace(settings, query_skill_path=settings.project_root / "skills/query-writing/baseline.md")
    overrides = {key: getattr(args, key) for key in (
        "memory_build", "memory_similarity_threshold", "memory_candidates", "memory_top_k", "memory_alpha", "memory_context_chars")
        if getattr(args, key) is not None}
    for source, target in (("skill", "query_skill_path"), ("model", "model_name"),
                           ("embedding_model", "memory_embedding_model"), ("embedding_base_url", "memory_embedding_base_url")):
        if getattr(args, source) is not None:
            overrides[target] = getattr(args, source)
    settings = replace(settings, **overrides, model_retries=0)
    paths = {role: getattr(args, role).resolve() for role in ("update", "validation", "holdout")}
    splits = {role: load_jsonl(path) for role, path in paths.items()}
    if args.check_only:
        from .data import check_splits
        from text2sql_evolver.memory.memrl import require_learning_source
        from text2sql_evolver.utils.paths import resolve_database_path
        for role in ("update", "validation"):
            require_learning_source(role, str(paths[role]))
        for examples in splits.values():
            for example in examples:
                path = resolve_database_path(example.db_path, settings.database_path)
                if not path.is_file():
                    parser.error(f"Missing database: {path}")
        print(json.dumps({"config": asdict(config), "splits": check_splits(splits), "model": settings.model_name}, indent=2))
        return
    if "skill_memory" in config.arms and not settings.memory_embedding_model:
        parser.error("skill_memory requires --embedding-model or TEXT2SQL_MEMORY_EMBEDDING_MODEL")
    result = OfflineExperiment(settings, config).run(splits, args.output_dir, dataset_paths=paths)
    print(json.dumps({"status": result["status"], "aggregate": result["aggregate"],
                      "manifest": str(args.output_dir / "manifest.json")}, indent=2))


if __name__ == "__main__":
    main()
