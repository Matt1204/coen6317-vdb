"""Pure policy decisions plus a periodic event-loop-owned controller."""

import asyncio
import math
from pathlib import Path

from vdb.offline.artifacts import read_json, verify_stage
from .status import snapshot


def validate_selection(config, manifest):
    if config.selection_path is None:
        return None
    path = Path(config.selection_path)
    stage = verify_stage(path.parent, "select")
    if path.name not in stage["output_checksums"]:
        raise ValueError("Selection is not covered by its stage checksum")
    selection = read_json(path)
    floor = selection.get("quality_floor")
    if type(floor) not in (int, float) or not math.isfinite(floor) or not 0 <= floor <= 1:
        raise ValueError("Invalid calibration quality floor")
    if selection["index_id"] != manifest.index_id or selection["dataset_id"] != manifest.dataset_id:
        raise ValueError("Selection does not belong to this index/dataset")
    candidates = selection["candidate_nprobes"]
    if not candidates or candidates != sorted(set(candidates)) or any(type(p) is not int or not 1 <= p <= manifest.nlist for p in candidates):
        raise ValueError("Invalid selected candidates")
    measured = {r["nprobe"]: r["mean_recall_at_10"] for r in selection["measurements"]}
    if any(p not in measured or type(measured[p]) not in (int, float) or not math.isfinite(measured[p])
           or not floor <= measured[p] <= 1 for p in candidates):
        raise ValueError("Selection includes an unmeasured or below-floor candidate")
    requested = config.controller.candidate_nprobes if config.controller else [config.initial_nprobe]
    if not set(requested) <= set(candidates) or config.initial_nprobe not in candidates:
        raise ValueError("Configured nprobe is outside the measured selection")
    return selection


def evaluate(config, status, current, last_change_ns, now_ns, *, previous=None):
    recent = status["recent"]
    samples = recent["sample_count"] if config.algorithm == "latency" else recent["outcome_count"]
    p95 = recent["p95_service_ms"]
    score = status["health_score"]
    sampled_ns = status.get("sampled_ns", now_ns)
    arrival_qps = recent.get("arrival_count", samples) / config.window_s
    elapsed_s = (now_ns - last_change_ns) / 1e9 if last_change_ns is not None else math.inf
    down_remaining = max(0.0, config.cooldown_s - elapsed_s)
    up_cooldown_s = config.up_cooldown_s if config.up_cooldown_s is not None else config.cooldown_s
    up_remaining = max(0.0, up_cooldown_s - elapsed_s)
    probes = config.candidate_nprobes
    position = probes.index(current)
    next_probe, reason = current, "deadband"
    sustained_down = False
    if config.algorithm == "latency":
        down = p95 is not None and p95 > config.upper_ms
        up = p95 is not None and p95 < config.lower_ms
    else:
        down = score < config.lower_health
        up = score > config.upper_health
        threshold = (config.sustained_down_health or {}).get(current)
        sustained_down = (
            not down and threshold is not None and score < threshold and previous is not None
            and previous["old_nprobe"] == current and previous["samples"] >= config.min_samples
            and previous["window_end_ns"] < sampled_ns and previous["health_score"] < threshold
        )
    remaining = 0.0
    if samples < config.min_samples:
        reason = "insufficient_samples"
    elif down or sustained_down:
        remaining = down_remaining
        if remaining > 0:
            reason = "cooldown"
        else:
            reason = "down" if position else "at_floor"
            next_probe = probes[max(0, position - 1)]
    elif up:
        remaining = up_remaining
        if remaining > 0:
            reason = "cooldown"
        else:
            if config.up_max_qps is not None and arrival_qps > config.up_max_qps:
                reason = "load_too_high"
            elif config.algorithm == "health" and recent.get("failure_count", 0):
                reason = "errors_present"
            else:
                reason = "up" if position < len(probes) - 1 else "at_ceiling"
                next_probe = probes[min(len(probes) - 1, position + 1)]
    # The window ends when the node measured load, even if the decision comes later.
    decision = {"decision_ns": now_ns, "window_start_ns": sampled_ns - int(config.window_s * 1e9),
                "window_end_ns": sampled_ns, "samples": samples, "p95_ms": p95, "health_score": score,
                "algorithm": config.algorithm, "arrival_qps": arrival_qps,
                "up_max_qps": config.up_max_qps,
                "old_nprobe": current, "new_nprobe": next_probe,
                "reason": reason, "cooldown_remaining_s": remaining,
                "overload_at_floor": reason == "at_floor"}
    if reason == "down" and sustained_down:
        decision["down_trigger"] = "sustained_health"
    return decision


async def run_controller(runtime):
    config = runtime.config.controller
    interval = int(config.interval_s * 1e9)
    scheduled = runtime.now_ns() + interval
    while True:
        await asyncio.sleep(max(0, scheduled - runtime.now_ns()) / 1e9)
        state = runtime.health_sample or snapshot(runtime)
        now = runtime.now_ns()
        decision = evaluate(config, state, runtime.current_nprobe, runtime.last_change_ns, now,
                            previous=runtime.last_decision)
        decision["scheduled_ns"] = scheduled
        decision["status_sequence"] = state["sequence"]
        decision["accepting"] = runtime.ready
        decision["health_components"] = state["health_components"]
        if decision["new_nprobe"] != runtime.current_nprobe:
            runtime.current_nprobe = decision["new_nprobe"]
            runtime.last_change_ns = now
            runtime.policy_version += 1
        runtime.last_decision = decision
        decision["policy_version"] = runtime.policy_version
        runtime.telemetry.emit("control", decision)
        # Skip missed ticks; never make catch-up adjustments.
        scheduled += ((now - scheduled) // interval + 1) * interval
