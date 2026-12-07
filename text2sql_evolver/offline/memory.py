"""Update-only memory: measured facts, hypotheses, and immutable revision proposals."""
import json
from pathlib import Path

from text2sql_evolver.llm import complete_text
from text2sql_evolver.memory.memrl import database_scope, source_keys, digest
from .execution import json_object


def recall(memory, group, skill):
    if not memory:
        return []
    hits = {}
    # At most one query per database/mechanism, followed by a global rerank.
    intents = {}
    for row in group:
        scope = database_scope(Path(row["db_path"]))
        intents.setdefault(scope, row["question"] + "\n" + row["mechanism"] + "\n" + " ".join(row["categories"]))
    for scope, intent in intents.items():
        for hit in memory.retrieve(intent, scope=scope, consumer="optimizer", skill_text=skill,
                                   kinds={"skill_update", "skill_validation"}):
            if hit["memory_id"] not in hits or hit["similarity"] > hits[hit["memory_id"]]["similarity"]:
                hits[hit["memory_id"]] = hit
    ranked = sorted(hits.values(), key=lambda h: (-h["q_value"], -h["similarity"], h["memory_id"]))
    selected, remaining = [], memory.settings.memory_context_chars
    for hit in ranked:
        if len(selected) == memory.settings.memory_top_k:
            break
        if len(hit["content"]) <= remaining:
            selected.append(hit)
            remaining -= len(hit["content"])
    return selected


def learn_update(memory, *, group, validation, skill, plan, candidates, chosen_id, recalled, event_id, config):
    if not memory or not memory.learning or not candidates:
        return {"added_ids": [], "feedback": {}}
    # One credit event for the whole update decision, rather than rewarding once per candidate.
    evaluated = [c for c in candidates if c.get("validation_completed")]
    reward = 1.0 if chosen_id else -1.0
    feedback = memory.feedback(recalled, reward=reward, event_id=event_id,
        role="validation", dataset="validation.jsonl") if evaluated else {}
    sources = set()
    for row in list(group) + list(validation):
        scope = database_scope(Path(row["db_path"]))
        sources.update(source_keys(row["question"], scope, row["id"], row.get("source_id")))
    for hit in recalled:
        sources.update(hit.get("source_keys", []))
    added, scopes = [], {}
    for row in group:
        scopes.setdefault(database_scope(Path(row["db_path"])), row)
    for candidate in candidates:
        if not candidate.get("validation_completed"):
            continue  # Infrastructure failures cannot validate a hypothesis or punish memory.
        outcome = "accepted" if candidate["id"] == chosen_id else (
            "passed_not_selected" if candidate["gate"]["accepted"] else "rejected")
        facts = {"validation": candidate["gate"], "decision": outcome,
                 "candidate_hash": candidate["scope_check"]["after_hash"],
                 "old_skill_hash": candidate["scope_check"]["before_hash"]}
        evidence = {"observed_facts": facts, "hypothesis": plan,
                    "method": candidate["method"], "scope": plan["scope"],
                    "original_skill": skill, "candidate_section": candidate["section_text"],
                    "validation_changes": candidate.get("validation_changes", []),
                    "reused_memory_ids": [h["memory_id"] for h in recalled],
                    "interpretation_status": "LLM explanation; empirical result applies to this validation set",
                    "credit_assignment": "shared update-level reward, not causal per-memory attribution"}
        for scope, row in scopes.items():
            added.append(memory.remember(
                intent=row["question"] + "\n" + plan["mechanism"] + "\n" + " ".join(plan["categories"]),
                evidence=evidence, scope=scope, role="validation", dataset="validation.jsonl",
                source_keys=sources, run_id=event_id, kind="skill_update", outcome=outcome, skill_text=skill))
    revisions = []
    if config.memory_revisions and reward < 0 and evaluated:
        for hit in recalled:
            proposals = propose_revision(memory, hit, event_id, candidates, config.revision_min_negative_feedback)
            if proposals:
                revisions.append(proposals)
    return {"added_ids": added, "feedback": feedback, "reward": reward if evaluated else None,
            "credit_assignment": "shared_update_outcome", "revision_proposals": revisions}


def propose_revision(memory, hit, event_id, candidates, minimum):
    # Proposals are stored separately and excluded from retrieval until independently validated.
    with memory.store.connect() as db:
        negative = [json.loads(r["payload"]) for r in db.execute("SELECT payload FROM feedback")]
    negative = [e for e in negative if e.get("reward", 0) < 0 and hit["memory_id"] in e.get("ids", [])]
    if len(negative) < minimum:
        return None
    payload = {"memory": hit, "negative_feedback_count": len(negative),
               "recent_validation": [{"id": c["id"], "gate": c.get("gate")} for c in candidates],
               "output": {"proposed_content": "qualified revised experience", "reason": "evidence and limits"}}
    proposal = json_object(complete_text(memory.settings,
        "Propose a revision to a historical experience after adverse update feedback. "
        "Feedback is shared, not proof this memory caused failure. Preserve facts, narrow applicability. Return JSON.",
        json.dumps(payload, ensure_ascii=False), max_tokens=700))
    proposal.update(parent_memory_id=hit["memory_id"], evidence_event=event_id,
                    status="proposed_unvalidated", negative_feedback_count=len(negative))
    with memory.store.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS revision_proposals (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO revision_proposals VALUES (?, ?)",
                   (digest(hit["memory_id"] + event_id), json.dumps(proposal, ensure_ascii=False)))
    return proposal
