from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from text2sql_evolver.config import Settings
from text2sql_evolver.dataset import Example
from text2sql_evolver.llm import complete_text, track_usage, usage_summary
from text2sql_evolver.memory.memrl import MemRLMemory
from text2sql_evolver.offline.config import ExperimentConfig
from text2sql_evolver.offline.data import check_splits, grouped_split
from text2sql_evolver.offline.execution import QueryLoop, metrics
from text2sql_evolver.offline.experiment import OfflineExperiment
from text2sql_evolver.offline.updates import UpdateProposer, apply_scoped_edit, gate, pareto_front
from text2sql_evolver.sql_analyzer import analyze_failures


@pytest.fixture
def settings(tmp_path):
    db = tmp_path / "people.sqlite"
    with sqlite3.connect(db) as con:
        con.executescript("CREATE TABLE people(name TEXT); INSERT INTO people VALUES ('Ann'), ('Bob');")
    skill = tmp_path / "skill.md"
    skill.write_text("# SQL\n\n## Core Workflow\nBASE\n\n## Safety\nRead only.\n")
    return Settings(tmp_path, db, tmp_path / "update.jsonl", tmp_path / "reports", "fixture-model", "unused", "", skill,
                    memory_embedding_model="fixture-embedding", memory_build="trajectory")


def example(id, question=None, **kwargs):
    return Example(id, question or id, "SELECT name FROM people -- GOLD_SENTINEL", (), db_id="people", **kwargs)


def test_query_tools_repairs_and_reference_isolation(settings):
    prompts = []
    responses = [{"action": "execute_sql", "sql": "SELECT missing FROM people"},
                 {"action": "schema"}, {"action": "final", "sql": "SELECT name FROM people"}]
    def completion(settings, system, user, max_tokens):
        prompts.append(user)
        assert "GOLD_SENTINEL" not in user
        return json.dumps(responses[len(prompts) - 1])
    result = QueryLoop(settings, ExperimentConfig(), completion).run(example("x"), settings.query_skill_path.read_text())
    assert result["correct"] is True
    assert len(result["tool_trace"]) == 3
    assert "no such column" in prompts[1]
    assert result["attempts"][0]["semantic_correctness"] is None
    assert not result["retrieved_memories"]


def test_budget_and_invalid_reference_denominator(settings):
    loop = QueryLoop(settings, ExperimentConfig(max_turns=2),
                     lambda *a, **kw: '{"action":"execute_sql","sql":"SELECT name FROM people"}')
    failed = loop.run(example("timeout"), "skill")
    assert failed["stop_reason"] == "turn_budget_exhausted"
    assert failed["correct"] is False  # last successful tool call isn't an implicit final answer
    invalid = loop.run(replace(example("invalid"), gold_sql="SELECT missing FROM people"), "skill")
    assert invalid["correct"] is None
    assert metrics([failed, invalid]) == {"total": 2, "denominator": 1, "correct": 0,
        "invalid_reference": 1, "accuracy": 0.0, "category_failures": {c: 1 for c in failed["categories"]}}


def test_multilabel_clues_and_equivalent_sql():
    diagnoses = analyze_failures("names filtered", "SELECT name FROM people", "SELECT COUNT(*) FROM people WHERE name='Ann'",
                                "execution_mismatch", [("Ann",), ("Bob",)], [(1,)])
    assert {"aggregation", "filtering", "projection", "result_shape"} <= {d["category"] for d in diagnoses}
    assert analyze_failures("names", "SELECT name FROM people", "SELECT p.name FROM people p", "execution_match") == []
    assert analyze_failures("names", "SELECT 1", "bad", "gold_sql_failed: syntax") == []


def test_source_group_leakage_and_duplicate_question():
    a = example("a", "original", source_id="s1")
    b = example("b", "rewritten", source_id="s1")
    with pytest.raises(ValueError, match="leakage"):
        check_splits({"update": [a], "validation": [b], "holdout": [example("h")]})
    with pytest.raises(ValueError, match="leakage"):
        check_splits({"update": [a], "validation": [example("other", "  ORIGINAL  ")], "holdout": [example("h")]})
    splits = grouped_split([a, b] + [example(str(i)) for i in range(20)], seed=7)
    assert len({role for role, rows in splits.items() if any(e.id in {"a", "b"} for e in rows)}) == 1
    assert sum(len(rows) for rows in splits.values()) == 22
    assert grouped_split([a, b] + [example(str(i)) for i in range(20)], seed=7) == splits


def test_scoped_patch_preserves_other_sections(settings):
    old = settings.query_skill_path.read_text()
    new, check = apply_scoped_edit(old, "## Core Workflow", "## Core Workflow\nChoose the requested entity.\n", 100)
    assert new.endswith("## Safety\nRead only.\n")
    assert check["outside_scope_unchanged"]
    with pytest.raises(ValueError, match="unknown scope"):
        apply_scoped_edit(old, "## Safety", "## Safety\nWrites allowed", 100)
    with pytest.raises(ValueError, match="escapes"):
        apply_scoped_edit(old, "## Core Workflow", "## Core Workflow\nChanged\n## Safety\nWrites allowed", 100)


def row(id, correct, categories=()):
    return {"id": id, "correct": correct, "categories": list(categories), "evaluation_status": "evaluated"}


def test_gate_requires_fixed_target_ids_and_regression_budget():
    before = [row("target", False, ["aggregation"]), row("other", False), row("protected", True)]
    after = [row("target", False, ["projection"]), row("other", True), row("protected", True)]
    result = gate(before, after, ["target"], True, ExperimentConfig())
    assert not result["accepted"]
    assert result["target_improved_ids"] == []
    after = [row("target", True), row("other", True), row("protected", False)]
    assert not gate(before, after, ["target"], True, ExperimentConfig())["accepted"]
    assert gate(before, after, ["target"], True, ExperimentConfig(max_regressions=1))["accepted"]
    assert not gate(before, after, ["target"], False, ExperimentConfig(max_regressions=1))["accepted"]


def test_pareto_preserves_tradeoffs_and_does_not_imply_acceptance():
    a = {"id": "a", "gate": {"accuracy": .8, "retention": 1, "accepted": True}}
    b = {"id": "b", "gate": {"accuracy": .9, "retention": .8, "accepted": False}}
    c = {"id": "c", "gate": {"accuracy": .7, "retention": .7, "accepted": False}}
    assert pareto_front([a, b, c], ("accuracy", "retention")) == [a, b]


class Embedder:
    def embed(self, texts):
        return [[1., 0.] for _ in texts]


class FixtureModel:
    """Deterministic lifecycle fixture, not a model-accuracy experiment."""
    def __init__(self):
        self.sql_prompts, self.patch_prompts = [], []

    def __call__(self, settings, system, user, max_tokens):
        data = json.loads(user)
        if system.startswith("Solve a Text-to-SQL"):
            assert "GOLD_SENTINEL" not in user
            assert "historical_experiences" not in user
            self.sql_prompts.append(data)
            skill = data["current_skill"]
            correct = (("TARGETED" in skill) or
                       ("OVERBROAD" in skill and data["question"].startswith("target")) or
                       ("OVERBROAD" not in skill and not data["question"].startswith("target")))
            return json.dumps({"action": "final", "sql": "SELECT name FROM people" if correct else "SELECT 1 FROM people"})
        if system.startswith("Diagnose offline"):
            return json.dumps({"diagnoses": [{"id": r["id"], "categories": ["projection"], "route": "query_skill",
                "confidence": .95, "mechanism": "answer column mismatch", "reason": "requested name is missing"}
                for r in data["failures"]]})
        if system.startswith("Form ONE"):
            return json.dumps({"observation": "wrong output column", "mechanism": "answer column mismatch",
                "categories": ["projection"], "scope": "## Core Workflow", "change": "separate answer columns",
                "expected_improvements": "name queries", "regression_risks": "preserve correct queries"})
        if system.startswith("Generate a concrete"):
            self.patch_prompts.append(data)
            learned = bool(data["evidence"]["historical_experiences"]) and data["candidate_index"] == 1
            return json.dumps({"section_text": "## Core Workflow\n" + ("TARGETED" if learned else "OVERBROAD"),
                               "method": "scope correction" if learned else "overbroad attempt"})
        raise AssertionError(system)


def test_continuous_update_only_memory_repeats_holdout_and_rejection(settings, tmp_path):
    config = ExperimentConfig(batch_size=2, rounds=2, repeats=2, min_support=1,
                              arms=("baseline", "skill_memory"), shuffle=False)
    model = FixtureModel()
    factory = lambda s: MemRLMemory(s, embedder=Embedder())
    experiment = OfflineExperiment(settings, config, loop=QueryLoop(settings, config, model),
        proposer=UpdateProposer(settings, config, model), memory_factory=factory)
    splits = {"update": [example("u1", "target one"), example("u2", "protected one"),
                         example("u3", "target two"), example("u4", "protected two")],
              "validation": [example("v1", "target validation"), example("v2", "protected validation")],
              "holdout": [example("h1", "target holdout"), example("h2", "protected holdout")]}
    original = settings.query_skill_path.read_bytes()
    report = experiment.run(splits, tmp_path / "experiment")
    assert report["status"] == "complete"
    assert settings.query_skill_path.read_bytes() == original
    for r in report["results"]:
        assert r["rounds"] == 2
        if r["arm"] == "skill_memory":
            assert r["batches"][0]["decision"] == "retained"
            assert r["batches"][0]["memory_recall"] == []  # repeat starts with empty memory
            assert r["batches"][1]["memory_recall"]
            assert r["batches"][1]["decision"] == "accepted"
            assert r["holdout"]["after"]["accuracy"] == 1
            assert r["holdout"]["memory_checksum_before"] == r["holdout"]["memory_checksum_after"]
            with sqlite3.connect(Path(r["directory"]) / "memory.sqlite") as db:
                contents = [json.loads(row[0]) for row in db.execute("SELECT metadata FROM experiences")]
                assert {d["kind"] for d in contents} == {"skill_update"}
                assert all(d["role"] == "validation" for d in contents)
                assert {d["outcome"] for d in contents} >= {"accepted", "rejected"}
    # Final test tasks were never passed to the optimizer, even in a later repeat.
    assert all("target holdout" not in json.dumps(p) for p in model.patch_prompts)
    assert all("GOLD_SENTINEL" not in json.dumps(p) for p in model.sql_prompts)


def test_candidate_execution_error_retains_current_skill(settings, tmp_path):
    config = ExperimentConfig(batch_size=1, repeats=1, min_support=1, arms=("skill_only",))
    model = FixtureModel()
    loop = QueryLoop(settings, config, model)
    original_run = loop.run
    def crash(example, skill):
        if "OVERBROAD" in skill:
            raise RuntimeError("candidate process crashed")
        return original_run(example, skill)
    loop.run = crash
    experiment = OfflineExperiment(settings, config, loop=loop, proposer=UpdateProposer(settings, config, model))
    report = experiment.run({"update": [example("u", "target update")],
        "validation": [example("v", "target validation")], "holdout": [example("h", "target holdout")]}, tmp_path / "crash")
    arm = report["results"][0]
    assert arm["final_skill_hash"] == arm["initial_skill_hash"]
    assert all(not c["validation_completed"] for c in arm["batches"][0]["candidates"])


def test_usage_nested_collection_and_failures(settings, monkeypatch):
    response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=3),
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: response)))
    monkeypatch.setattr("text2sql_evolver.llm.create_client", lambda _: client)
    with track_usage() as outer:
        with track_usage() as inner:
            assert complete_text(settings, "s", "u") == "ok"
        assert len(inner) == 1
    assert usage_summary(outer)["input_tokens"] == 10
    assert usage_summary(outer)["output_tokens"] == 3


def test_memrl_revision_is_separate_unvalidated_evidence(settings):
    from text2sql_evolver.offline.memory import propose_revision
    from text2sql_evolver.memory.memrl import database_scope
    memory = MemRLMemory(replace(settings, memory_mode="learn"), embedder=Embedder())
    scope = database_scope(settings.database_path)
    mid = memory.remember(intent="projection issue", evidence={"facts": "patch rejected"}, scope=scope,
        role="validation", dataset="validation.jsonl", source_keys=[], run_id="r", kind="skill_update",
        outcome="rejected", skill_text="skill")
    hits = memory.retrieve("projection", scope=scope, consumer="optimizer", skill_text="skill")
    memory.feedback(hits, reward=-1, event_id="r1", role="validation", dataset="validation.jsonl")
    assert propose_revision(memory, hits[0], "r1", [], 2) is None
    assert memory.store.rows()[0]["id"] == mid


def test_memory_revision_proposal_does_not_replace_retrieved_content(settings, monkeypatch):
    from text2sql_evolver.offline.memory import propose_revision
    from text2sql_evolver.memory.memrl import database_scope
    memory = MemRLMemory(replace(settings, memory_mode="learn", memory_alpha=0), embedder=Embedder())
    scope = database_scope(settings.database_path)
    memory.remember(intent="projection issue", evidence={"facts": "patch rejected"}, scope=scope,
        role="validation", dataset="validation.jsonl", source_keys=[], run_id="r", kind="skill_update",
        outcome="rejected", skill_text="skill")
    hits = memory.retrieve("projection", scope=scope, consumer="optimizer", skill_text="skill")
    old_content = hits[0]["content"]
    for event in ("r1", "r2"):
        memory.feedback(hits, reward=-1, event_id=event, role="validation", dataset="validation.jsonl")
    monkeypatch.setattr("text2sql_evolver.offline.memory.complete_text", lambda *args, **kw:
                        '{"proposed_content":"Apply only to entity counts", "reason":"Two shared adverse outcomes"}')
    proposal = propose_revision(memory, hits[0], "r2", [], 2)
    assert proposal["status"] == "proposed_unvalidated"
    current = memory.retrieve("projection", scope=scope, consumer="optimizer", skill_text="skill")
    assert current[0]["content"] == old_content
    assert current[0]["q_value"] == 0  # alpha=0 is a working utility-learning ablation
    with memory.store.connect() as db:
        assert db.execute("SELECT count(*) FROM revision_proposals").fetchone()[0] == 1


def test_tool_blob_results_remain_serializable(settings):
    calls = []
    def completion(*args, **kwargs):
        calls.append(args[2])
        return json.dumps({"action": "execute_sql" if len(calls) == 1 else "final", "sql": "SELECT x'ff'"})
    result = QueryLoop(settings, ExperimentConfig(), completion).run(
        replace(example("blob"), gold_sql="SELECT x'ff'"), "skill")
    assert result["correct"]
    assert result["predicted_result"]["rows"] == [[{"hex": "ff"}]]
    json.dumps(result)


def test_builder_deduplicates_before_requested_count(settings, tmp_path, monkeypatch):
    from dataclasses import asdict
    from text2sql_evolver.offline.data import main
    rows = [asdict(example(str(i))) for i in range(3)]
    source = tmp_path / "source.jsonl"
    source.write_text("".join(json.dumps(r) + "\n" for r in rows + [rows[0]]))
    monkeypatch.setattr("sys.argv", ["build", "--input", str(source), "--output-dir", str(tmp_path / "splits"), "--limit", "4"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert not (tmp_path / "splits").exists()


def test_malformed_diagnosis_cannot_change_execution_correctness(settings):
    config = ExperimentConfig()
    model = lambda *a, **kw: '{"diagnoses": [{"id": "x", "route": "unlisted", "confidence": 99, "categories": ["invented"], "mechanism": "m"}]}'
    failed = {"id": "x", "correct": False, "evaluation_status": "evaluated", "categories": ["projection"],
              "predicted_result": {"rows": [[1]]}, "gold_result": {"rows": [["Ann"]]}}
    UpdateProposer(settings, config, model).diagnose([failed], "skill")
    assert failed["fix_route"] == "uncertain"
    assert failed["route_confidence"] == 0
    assert failed["correct"] is False
    assert failed["categories"] == ["projection"]


def test_cli_defaults_to_generic_baseline_not_historically_tuned_skill(settings, tmp_path, monkeypatch):
    from dataclasses import asdict
    from text2sql_evolver.offline.cli import main
    monkeypatch.setattr("text2sql_evolver.offline.cli.load_settings", lambda: settings)
    observed = []
    class Experiment:
        def __init__(self, supplied, config):
            observed.append(supplied.query_skill_path)
        def run(self, *args, **kwargs):
            return {"status": "fixture", "aggregate": {}}
    monkeypatch.setattr("text2sql_evolver.offline.cli.OfflineExperiment", Experiment)
    argv = ["offline", "--arms", "baseline", "--output-dir", str(tmp_path / "output")]
    for role in ("update", "validation", "holdout"):
        path = tmp_path / f"{role}.jsonl"
        path.write_text(json.dumps(asdict(example(role))) + "\n")
        argv += ["--" + role, str(path)]
    monkeypatch.setattr("sys.argv", argv)
    main()
    assert observed == [settings.project_root / "skills/query-writing/baseline.md"]
