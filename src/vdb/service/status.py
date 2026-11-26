"""Windowed service pressure and an explicitly configured, versioned health score."""

from collections import deque
from datetime import datetime, timezone

from vdb.metrics import nearest_rank
from .health import health_score


class StatusWindow:
    def __init__(self, window_s, budget_ms=None):
        self.window_ns = int(window_s * 1e9)
        self.samples = deque()
        self.outcomes = deque()
        self.arrivals = deque()
        self.budget_ms = budget_ms

    def prune(self, now):
        while self.samples and self.samples[0][0] <= now - self.window_ns:
            self.samples.popleft()
        while self.outcomes and self.outcomes[0][0] <= now - self.window_ns:
            self.outcomes.popleft()
        while self.arrivals and self.arrivals[0] <= now - self.window_ns:
            self.arrivals.popleft()

    def add_arrival(self, now):
        self.arrivals.append(now)
        self.prune(now)

    def add_outcome(self, now, failed, service_ms):
        late = self.budget_ms is not None and service_ms is not None and service_ms > self.budget_ms and not failed
        self.outcomes.append((now, bool(failed), late))
        self.prune(now)

    def add(self, finished, queue_ms, search_ms, now):
        self.samples.append((finished, queue_ms, search_ms))
        self.prune(now)

    def snapshot(self, now):
        self.prune(now)
        return {
            "window_s": self.window_ns / 1e9,
            "arrival_count": len(self.arrivals),
            "sample_count": len(self.samples),
            "p95_queue_ms": nearest_rank([x[1] for x in self.samples]),
            "p95_search_ms": nearest_rank([x[2] for x in self.samples]),
            "p95_service_ms": nearest_rank([x[1] + x[2] for x in self.samples]),
            "outcome_count": len(self.outcomes),
            "failure_count": sum(x[1] for x in self.outcomes),
            "late_success_count": sum(x[2] for x in self.outcomes),
        }


def _live_fields(runtime):
    return {
        "ready": runtime.ready,
        "accepting": runtime.ready,
        "reason": runtime.reason,
        "current_nprobe": runtime.current_nprobe,
        "policy_version": runtime.policy_version,
        "counters": dict(runtime.counters),
        "rejected_by_code": dict(runtime.rejected_by_code),
        "last_control_reason": runtime.last_decision["reason"] if runtime.last_decision else None,
        "overload_at_floor": bool(runtime.last_decision and runtime.last_decision["overload_at_floor"]),
    }


def current_status(runtime):
    sample = runtime.health_sample
    if sample is None:
        return snapshot(runtime)
    # Readiness, policy, and counts can change between health samples.
    return sample | _live_fields(runtime)


def snapshot(runtime):
    now = runtime.now_ns()
    runtime.status_sequence += 1
    waiting = [task.context.enqueued_ns for task in runtime.pending.values()
               if task.state == "queued"]
    active = runtime.active
    state = {
        "schema_version": 1,
        "node_id": runtime.config.node_id,
        "service_run_id": runtime.run_id,
        "index_id": runtime.core.manifest.index_id,
        "sequence": runtime.status_sequence,
        "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
        "sampled_ns": now,
        **_live_fields(runtime),
        "queue_depth": runtime.queue.qsize(),
        "queue_capacity": runtime.config.queue_capacity,
        "worker_busy": active is not None,
        "oldest_waiting_ms": (now - min(waiting)) / 1e6 if waiting else None,
        # Dispatch age is observable without a cross-thread mutation. It includes
        # executor scheduling and is deliberately not named native search time.
        "active_dispatch_elapsed_ms": (now - active.context.dispatched_ns) / 1e6 if active else None,
        "mode": runtime.config.mode,
        "candidate_nprobes": runtime.config.controller.candidate_nprobes if runtime.config.controller else [runtime.current_nprobe],
        "quality_floor": runtime.selection["quality_floor"] if runtime.selection else None,
        "recent": runtime.window.snapshot(now),
    }
    health = health_score(state, runtime.config.health)
    state.update(health_score=health["score"], health_metric_version=health["version"],
                 health_components=health["components"], service_budget_ms=health["budget_ms"])
    return state
