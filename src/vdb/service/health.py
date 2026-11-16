"""Versioned, configurable research metric; raw inputs always remain visible."""

VERSION = "weighted-pressure-v1"


def health_score(status, config):
    if config is None:
        return {"score": None, "version": None, "components": None, "budget_ms": None}
    recent = status["recent"]
    outcome_count = recent["outcome_count"]
    late = recent["late_success_count"]
    errors = recent["failure_count"]
    clip = lambda value: min(1.0, max(0.0, value))
    components = {
        "queue": clip(status["queue_depth"] / status["queue_capacity"]),
        "latency": clip((recent["p95_service_ms"] or 0) / config.budget_ms),
        "age": clip(max(status["oldest_waiting_ms"] or 0, status["active_dispatch_elapsed_ms"] or 0) / config.budget_ms),
        "miss": clip(late / outcome_count) if outcome_count else 0.0,
        "error": clip(errors / outcome_count) if outcome_count else 0.0,
    }
    penalty = sum(value * getattr(config, key + "_weight") for key, value in components.items())
    score = max(0.0, min(100.0, 100 * (1 - penalty))) if status["ready"] else 0.0
    return {"score": score, "version": VERSION, "components": components, "budget_ms": config.budget_ms}
