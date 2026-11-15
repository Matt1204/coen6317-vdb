"""Raw service pressure; no uncalibrated composite health score."""

from collections import deque
from datetime import datetime, timezone

from vdb.metrics import nearest_rank


class StatusWindow:
    def __init__(self, window_s):
        self.window_ns = int(window_s * 1e9)
        self.samples = deque()

    def prune(self, now):
        while self.samples and self.samples[0][0] <= now - self.window_ns:
            self.samples.popleft()

    def add(self, finished, queue_ms, search_ms, now):
        self.samples.append((finished, queue_ms, search_ms))
        self.prune(now)

    def snapshot(self, now):
        self.prune(now)
        return {
            "window_s": self.window_ns / 1e9,
            "sample_count": len(self.samples),
            "p95_queue_ms": nearest_rank([x[1] for x in self.samples]),
            "p95_search_ms": nearest_rank([x[2] for x in self.samples]),
            "p95_service_ms": nearest_rank([x[1] + x[2] for x in self.samples]),
        }


def snapshot(runtime):
    now = runtime.now_ns()
    runtime.status_sequence += 1
    waiting = [task.context.enqueued_ns for task in runtime.pending.values()
               if task.state == "queued"]
    active = runtime.active
    return {
        "schema_version": 1,
        "node_id": runtime.config.node_id,
        "service_run_id": runtime.run_id,
        "index_id": runtime.core.manifest.index_id,
        "sequence": runtime.status_sequence,
        "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
        "sampled_ns": now,
        "ready": runtime.ready,
        "accepting": runtime.ready,
        "reason": runtime.reason,
        "queue_depth": runtime.queue.qsize(),
        "queue_capacity": runtime.config.queue_capacity,
        "worker_busy": active is not None,
        "oldest_waiting_ms": (now - min(waiting)) / 1e6 if waiting else None,
        # Dispatch age is observable without a cross-thread mutation. It includes
        # executor scheduling and is deliberately not named native search time.
        "active_dispatch_elapsed_ms": (now - active.context.dispatched_ns) / 1e6 if active else None,
        "mode": runtime.config.mode,
        "current_nprobe": runtime.current_nprobe,
        "policy_version": 1,
        "recent": runtime.window.snapshot(now),
        "counters": dict(runtime.counters),
        "rejected_by_code": dict(runtime.rejected_by_code),
        "health_score": None,
        "health_metric_version": None,
    }
