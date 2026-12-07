"""Evidence -> routed mechanism -> hypothesis -> scoped Skill candidates."""
from collections import defaultdict
import difflib
import json
import re

from text2sql_evolver.editors.patch_generator import SkillPatchGenerator
from text2sql_evolver.failure_store import FailureStore
from text2sql_evolver.llm import complete_text
from text2sql_evolver.sql_analyzer import CATEGORIES
from .execution import json_object, fingerprint


ROUTES = {"query_skill", "schema_context", "value_lookup_tool", "inner_repair", "environment", "benchmark_noise", "uncertain"}
NEW_SECTION = "## Learned Update Rules"


def sections(skill):
    headings = list(re.finditer(r"^(#{2,3}) [^\n]+$", skill, re.M))
    result = {}
    for i, match in enumerate(headings):
        heading = match.group().strip()
        if "safety" in heading.lower():
            continue
        end = next((h.start() for h in headings[i + 1:] if len(h.group(1)) <= len(match.group(1))), len(skill))
        if heading in result:
            raise ValueError(f"Ambiguous repeated section: {heading}")
        result[heading] = (match.start(), end)
    return result


def apply_scoped_edit(skill, scope, replacement, max_words):
    if not isinstance(replacement, str) or not replacement.strip():
        raise ValueError("empty section replacement")
    replacement = replacement.strip() + "\n\n"
    if replacement.splitlines()[0] != scope:
        raise ValueError("replacement must start with the agreed section heading")
    level = len(scope) - len(scope.lstrip("#"))
    if any(len(m.group(1)) <= level for m in re.finditer(r"^(#{1,6}) ", "\n".join(replacement.splitlines()[1:]), re.M)):
        raise ValueError("replacement escapes the agreed section")
    available = sections(skill)
    if scope in available:
        start, end = available[scope]
        old = skill[start:end]
        # A parent section containing Safety cannot be selected either.
        if re.search(r"^#{1,6} .*safety", old, re.I | re.M):
            raise ValueError("Safety section is immutable")
    elif scope == NEW_SECTION:
        start = end = len(skill)
        old = ""
        replacement = ("\n" if skill.endswith("\n") else "\n\n") + replacement
    else:
        raise ValueError("unknown scope")
    # Bound changed words rather than penalizing a long unchanged section.
    changed = sum(len(line[2:].split()) for line in difflib.ndiff(old.splitlines(), replacement.splitlines())
                  if line.startswith(("+ ", "- ")))
    if changed > max_words:
        raise ValueError(f"patch word budget exceeded: {changed}")
    candidate = skill[:start] + replacement + skill[end:]
    return candidate, {"scope": scope, "changed_words": changed, "outside_scope_unchanged": True,
                       "before_hash": fingerprint(skill), "after_hash": fingerprint(candidate)}


def compact(row):
    return {k: row.get(k) for k in ("id", "source_id", "question", "db_id", "schema", "evidence_hint",
            "predicted_sql", "gold_sql", "correct", "reason", "diagnostics", "categories", "fix_route",
            "route_confidence", "mechanism", "route_reason", "attempts")} | {
            "predicted_rows": row["predicted_result"]["rows"][:10],
            "gold_rows": row["gold_result"]["rows"][:10]}


class UpdateProposer:
    def __init__(self, settings, config, completion=None):
        self.settings, self.config = settings, config
        self.completion = completion or complete_text

    def _json(self, system, payload, max_tokens=3000):
        prompt = json.dumps(payload, ensure_ascii=False)
        raw = self.completion(self.settings, system, prompt, max_tokens=max_tokens)
        try:
            return json_object(raw)
        except (ValueError, TypeError):
            return json_object(self.completion(self.settings, "Repair the response into the requested JSON object. Preserve meaning.",
                json.dumps({"request": payload, "response": raw}), max_tokens=max_tokens))

    def diagnose(self, rows, skill):
        failures = [r for r in rows if r["correct"] is False and r["evaluation_status"] == "evaluated"]
        if not failures:
            return []
        payload = {"current_skill": skill, "failures": [compact(r) for r in failures],
                   "categories": list(CATEGORIES), "routes": sorted(ROUTES),
                   "output": {"diagnoses": [{"id": "task ID", "categories": ["aggregation"],
                        "route": "query_skill", "confidence": 0.0, "mechanism": "shared precise failure mechanism",
                        "reason": "evidence explaining repair ownership"}]}}
        result = self._json(
            "Diagnose offline SQL failures. Execution mismatch is established; structural differences are only clues. "
            "Choose multiple relevant categories if needed, and a repair route per task. Use query_skill only if "
            "the visible schema/evidence suffices for a reusable writing rule. Separate missing information/tools "
            "and environment errors. Group genuinely shared mechanisms with the same mechanism string. "
            "Do not infer root cause from a category alone. Return JSON.", payload)
        decisions = {}
        for d in result.get("diagnoses", []):
            if isinstance(d, dict):
                decisions[str(d.get("id"))] = d
        for row in failures:
            d = decisions.get(row["id"], {})
            route = d.get("route", "uncertain")
            if route not in ROUTES:
                route = "uncertain"
            try:
                confidence = float(d.get("confidence", 0))
                if not 0 <= confidence <= 1:
                    confidence = 0.0
            except (ValueError, TypeError):
                confidence = 0.0
            model_categories = [c for c in d.get("categories", []) if c in CATEGORIES]
            row["categories"] = sorted(set(row["categories"]) | set(model_categories))
            if len(row["categories"]) > 1 and "semantic_mismatch" in row["categories"]:
                row["categories"].remove("semantic_mismatch")
            row.update(fix_route=route, route_confidence=confidence,
                       mechanism=str(d.get("mechanism") or ""), route_reason=str(d.get("reason") or "missing diagnosis"),
                       llm_categories=model_categories)
        return failures

    def supported_group(self, rows):
        groups = defaultdict(list)
        for row in rows:
            if (row.get("fix_route") == "query_skill" and row.get("mechanism")
                    and row.get("route_confidence", 0) >= self.config.route_confidence):
                groups[row["mechanism"]].append(row)
        valid = [g for g in groups.values() if len({(r.get("db_id") or r["db_path"], r.get("source_id") or r["id"]) for r in g}) >= self.config.min_support]
        return sorted(valid, key=lambda g: (-len(g), g[0]["mechanism"]))[0] if valid else []

    def evidence_packet(self, rows, group, skill, memories):
        store = FailureStore()
        categories = sorted({c for r in group for c in r["categories"]})
        for row in group:
            for category in row["categories"]:
                store.add(compact(row) | {"category": category, "evidence": row["route_reason"]})
        packet = SkillPatchGenerator(self.settings).build_evidence_packet(store)
        packet.update(current_skill=skill, current_skill_hash=fingerprint(skill),
                      relevant_successes=[compact(r) for r in rows if r["correct"] is True][:8],
                      target_categories=categories, failure_mechanism=group[0]["mechanism"],
                      supported_task_ids=[r["id"] for r in group],
                      historical_experiences=memories,
                      editable_sections=list(sections(skill)) + ([NEW_SECTION] if NEW_SECTION not in sections(skill) else []),
                      validation_requirements={"min_target_improvements": self.config.min_target_improvements,
                        "max_regressions": self.config.max_regressions, "min_accuracy_delta": self.config.min_accuracy_delta},
                      historical_evidence_policy="Rejected approaches are counterevidence. Distinguish observed outcomes from hypotheses.")
        return packet

    def hypothesis(self, packet):
        payload = {"evidence": packet, "output": {"observation": "what happened", "mechanism": "why it may happen",
            "categories": packet["target_categories"], "scope": "exact editable heading", "change": "concrete proposed rule change",
            "expected_improvements": "which tasks should benefit", "regression_risks": "which correct behaviors to preserve"}}
        plan = self._json("Form ONE testable Skill update hypothesis from the evidence. Choose one editable section. "
                          "Use current rules and historical experience; preserve their valid boundaries. No task-specific answers. Return JSON.", payload)
        for key in ("observation", "mechanism", "scope", "change", "expected_improvements", "regression_risks"):
            if not isinstance(plan.get(key), str) or not plan[key].strip():
                raise ValueError(f"Hypothesis missing {key}")
        if plan["scope"] not in packet["editable_sections"]:
            raise ValueError("Hypothesis scope is not editable")
        cats = plan.get("categories", [])
        if not cats or set(cats) - set(packet["target_categories"]):
            raise ValueError("Hypothesis categories lack evidence")
        return plan

    def candidate(self, packet, plan, index, previous):
        payload = {"evidence": packet, "hypothesis": plan, "candidate_index": index,
                   "previous_alternatives": previous,
                   "output": {"section_text": "complete Markdown for the agreed section including its heading",
                              "method": "what changed and why"}}
        output = self._json(
            "Generate a concrete scoped query-writing Skill change. Output JSON. Replace only the agreed section. "
            "Preserve other valid rules within that section. Write operational SQL drafting steps, applicability and exceptions. "
            "Do not include gold answers, dataset IDs, or require gold comparison at inference. "
            "Try a materially different implementation from previous alternatives. The method is a hypothesis until evaluated.", payload)
        candidate, scope_check = apply_scoped_edit(packet["current_skill"], plan["scope"],
                                                   output.get("section_text"), self.config.max_patch_words)
        if candidate.strip() == packet["current_skill"].strip():
            raise ValueError("Candidate makes no change")
        return {"skill": candidate, "method": str(output.get("method", "")), "scope_check": scope_check,
                "section_text": output["section_text"], "hypothesis": plan}


def gate(before, after, target_ids, scope_ok, config):
    old, new = {r["id"]: r for r in before}, {r["id"]: r for r in after}
    if len(old) != len(before) or len(new) != len(after) or old.keys() != new.keys():
        raise ValueError("Validation requires matching unique IDs")
    if any(old[k]["evaluation_status"] != new[k]["evaluation_status"] for k in old):
        return {"accepted": False, "reasons": ["reference_status_changed"]}
    ids = {k for k in old if old[k]["evaluation_status"] == "evaluated"}
    fixed = sorted(k for k in ids if not old[k]["correct"] and new[k]["correct"])
    regressions = sorted(k for k in ids if old[k]["correct"] and not new[k]["correct"])
    targets = ids & set(target_ids)
    target_fixed = sorted(targets & set(fixed))
    n = len(ids)
    delta = (len(fixed) - len(regressions)) / n if n else 0
    reasons = []
    if not scope_ok:
        reasons.append("scope_violation")
    if not n:
        reasons.append("no_valid_reference_tasks")
    if len(target_fixed) < config.min_target_improvements:
        reasons.append("insufficient_target_repairs")
    if len(regressions) > config.max_regressions:
        reasons.append("regression_budget_exceeded")
    if delta < config.min_accuracy_delta or delta <= 0:
        reasons.append("insufficient_overall_improvement")
    correct_before = sum(old[k]["correct"] is True for k in ids)
    return {"accepted": not reasons, "reasons": reasons or ["all_gates_passed"],
            "denominator": n, "before_accuracy": correct_before / n if n else None,
            "accuracy": sum(new[k]["correct"] is True for k in ids) / n if n else 0,
            "accuracy_delta": delta, "improved_ids": fixed, "regression_ids": regressions,
            "target_ids": sorted(targets), "target_improved_ids": target_fixed,
            "target_gain": len(target_fixed) / len(targets) if targets else 0,
            "retention": 1 - len(regressions) / correct_before if correct_before else 1,
            "scope_ok": scope_ok}


def pareto_front(candidates, dimensions):
    # All candidates here were evaluated against the SAME current Skill and split.
    def dominates(a, b):
        return all(a["gate"][d] >= b["gate"][d] for d in dimensions) and any(a["gate"][d] > b["gate"][d] for d in dimensions)
    return [c for c in candidates if not any(dominates(other, c) for other in candidates if other is not c)]
