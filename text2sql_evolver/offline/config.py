from dataclasses import dataclass
import math


@dataclass(frozen=True)
class ExperimentConfig:
    batch_size: int = 16
    rounds: int | None = None  # None consumes the complete update split once
    repeats: int = 3
    seed: int = 42
    shuffle: bool = True
    arms: tuple[str, ...] = ("baseline", "skill_only", "skill_memory")
    max_turns: int = 6
    max_task_seconds: float = 180.0
    max_task_tokens: int = 12000
    response_tokens: int = 1200
    sql_timeout_ms: int = 5000
    preview_rows: int = 10
    min_support: int = 3
    route_confidence: float = 0.8
    candidate_count: int = 2
    max_patch_words: int = 200
    min_accuracy_delta: float = 0.0
    min_target_improvements: int = 1
    max_regressions: int = 0
    pareto: bool = True
    pareto_dimensions: tuple[str, ...] = ("accuracy", "target_gain", "retention")
    memory_revisions: bool = False
    revision_min_negative_feedback: int = 2
    # Numerical defaults are starting configurations, not measured optima.

    def __post_init__(self):
        for name in ("batch_size", "repeats", "max_turns", "max_task_tokens", "response_tokens",
                     "sql_timeout_ms", "preview_rows", "min_support", "candidate_count",
                     "max_patch_words", "revision_min_negative_feedback"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.rounds is not None and self.rounds < 1:
            raise ValueError("rounds must be positive or null")
        if not self.arms or len(set(self.arms)) != len(self.arms) or set(self.arms) - {"baseline", "skill_only", "skill_memory"}:
            raise ValueError("arms must be unique baseline/skill_only/skill_memory values")
        if not math.isfinite(self.max_task_seconds) or self.max_task_seconds <= 0:
            raise ValueError("invalid time budget")
        if not 0 <= self.route_confidence <= 1 or not 0 <= self.min_accuracy_delta <= 1:
            raise ValueError("invalid confidence or accuracy delta")
        if self.min_target_improvements < 1 or self.max_regressions < 0:
            raise ValueError("target improvement is required and regression budget must be nonnegative")
        if not self.pareto_dimensions or set(self.pareto_dimensions) - {"accuracy", "target_gain", "retention", "brevity"}:
            raise ValueError("unsupported Pareto dimensions")
