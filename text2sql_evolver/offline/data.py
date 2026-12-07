"""Source-grouped splits and fail-fast cross-split leakage checks."""
from dataclasses import asdict
import argparse
import json
from pathlib import Path
import random

from text2sql_evolver.dataset import load_jsonl
from .execution import fingerprint


def identity_keys(example):
    database = example.db_id or (str(Path(example.db_path).resolve()) if example.db_path else "default")
    normalized = " ".join(example.question.casefold().split())
    return {f"{database}:source:{example.source_id or example.id}",
            f"{database}:question:{fingerprint(normalized)}"}


def check_splits(splits):
    owners = {}
    for name, examples in splits.items():
        if not examples:
            raise ValueError(f"Empty {name} split")
        ids = [e.id for e in examples]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Duplicate task IDs in {name}")
        for example in examples:
            for key in identity_keys(example):
                if key in owners and owners[key] != name:
                    raise ValueError(f"Source/question leakage between {owners[key]} and {name}: {example.id}")
                owners[key] = name
    return {name: {"tasks": len(rows), "source_groups": len({next(k for k in identity_keys(e) if ':source:' in k) for e in rows})}
            for name, rows in splits.items()}


def grouped_split(examples, seed=42, ratios=(0.6, 0.2, 0.2)):
    if len(ratios) != 3 or any(r <= 0 for r in ratios) or abs(sum(ratios) - 1) > 1e-8:
        raise ValueError("Three positive ratios summing to one are required")
    parent = list(range(len(examples)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    seen = {}
    for i, e in enumerate(examples):
        for key in identity_keys(e):
            if key in seen:
                parent[root(i)] = root(seen[key])
            seen[key] = i
    groups = {}
    for i, e in enumerate(examples):
        groups.setdefault(root(i), []).append(e)
    groups = list(groups.values())
    if len(groups) < 3:
        raise ValueError("At least three independent source groups are required")
    random.Random(seed).shuffle(groups)
    result = {k: [] for k in ("update", "validation", "holdout")}
    names = list(result)
    for i, group in enumerate(groups):
        name = names[i] if i < 3 else max(names, key=lambda n: ratios[names.index(n)] * len(examples) - len(result[n]))
        result[name].extend(group)
    check_splits(result)
    return result


def main():
    parser = argparse.ArgumentParser(description="Build source-grouped BIRD-derived update/validation/holdout splits")
    parser.add_argument("--input", type=Path, required=True, help="Prepared BIRD JSONL, with original source_id for rewrites")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--ratios", nargs=3, type=float, default=(0.6, 0.2, 0.2))
    args = parser.parse_args()
    source_rows = load_jsonl(args.input)
    rows = list(dict.fromkeys(source_rows))  # exact duplicate records do not create new tasks
    if args.limit < 3 or len(rows) < args.limit:
        parser.error(f"Requested {args.limit} tasks; source contains {len(rows)} unique records ({len(source_rows)} raw rows). Supply enough real source tasks.")
    random.Random(args.seed).shuffle(rows)
    # Selecting a subset is allowed; all selected derivatives stay together.
    splits = grouped_split(rows[:args.limit], args.seed, tuple(args.ratios))
    args.output_dir.mkdir(parents=True, exist_ok=False)
    for role, examples in splits.items():
        for e in examples:
            if e.db_path and not Path(e.db_path).exists():
                raise FileNotFoundError(e.db_path)
        (args.output_dir / f"{role}.jsonl").write_text(
            "".join(json.dumps(asdict(e), ensure_ascii=False) + "\n" for e in examples))
    manifest = {"source": str(args.input.resolve()), "source_sha256": fingerprint(args.input.read_text()),
                "raw_rows": len(source_rows), "unique_records": len(rows), "exact_duplicates_removed": len(source_rows) - len(rows),
                "seed": args.seed, "requested_tasks": args.limit, "splits": check_splits(splits),
                "protocol": "source-grouped; execution correctness, not official BIRD leaderboard scoring",
                "reference_execution": "checked by evaluation; invalid references excluded from accuracy denominator"}
    (args.output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
