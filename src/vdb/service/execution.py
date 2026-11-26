"""A bounded application FIFO feeding exactly one persistent search thread."""

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import platform
import sys
import time
from uuid import uuid4

import faiss
import numpy as np

from vdb.search_core.index import InvalidSearchResult
from .models import Reply, RequestContext, SearchTask, WorkerOutcome
from .status import StatusWindow, snapshot
from .telemetry import Telemetry
from .control import run_controller, validate_selection


MESSAGES = {
    "invalid_query": "Invalid request ID or query vector.",
    "unsupported_media_type": "Expected application/json.",
    "queue_full": "Search queue is full.",
    "not_ready": "Search node is not ready.",
    "stopping": "Search node is stopping.",
    "observation_failed": "Search observation is unavailable.",
    "search_failed": "Search failed.",
    "invalid_search_result": "Search returned invalid results.",
    "client_disconnected": "Client disconnected.",
}


class ServiceRuntime:
    def __init__(self, config, core, *, clock=time.perf_counter_ns):
        if config.initial_nprobe > core.manifest.nlist:
            raise ValueError("initial_nprobe exceeds index nlist")
        self.config, self.core = config, core
        self.clock, self.origin = clock, clock()
        self.run_id = str(uuid4())
        self.current_nprobe = config.initial_nprobe
        self.selection = validate_selection(config, core.manifest)
        self.policy_version, self.last_change_ns, self.last_decision = 1, None, None
        self.controller_task = None
        self.queue = asyncio.Queue(maxsize=config.queue_capacity)
        self.pending = {}
        self.active = None
        self.ready, self.reason = False, "not_ready"
        self.failure_reason = None
        self.counters = Counter({name: 0 for name in (
            "received", "admitted", "rejected", "completed", "search_errors",
            "cancelled_before_search", "client_cancellations_observed")})
        self.rejected_by_code = Counter()
        self.window = StatusWindow(config.controller.window_s if config.controller else config.status_window_s,
                                   config.health.budget_ms if config.health else None)
        self.status_sequence = 0
        self.health_sample: dict | None = None
        self.executor = None
        self.dispatcher = None
        self.health_refresher = None
        self.telemetry = None
        self.on_fatal = None
        self.stopped = False

    def now_ns(self):
        return self.clock() - self.origin

    def manifest(self, status):
        return {
            "schema_version": 1, "service_run_id": self.run_id,
            "node_id": self.config.node_id, "status": status,
            "started_at_utc": self.started_at,
            "ended_at_utc": datetime.now(timezone.utc).isoformat() if status in {"complete", "failed"} else None,
            "resolved_config": self.config.model_dump(),
            "index": self.core.manifest.model_dump(),
            "selection": self.selection,
            "environment": {"python": platform.python_version(), "numpy": np.__version__,
                            "faiss": faiss.__version__, "platform": platform.platform(),
                            "faiss_threads": getattr(self, "runtime_threads", None)},
            "source_revision": None, "source_dirty": None,
            "counters": dict(self.counters), "failure_reason": self.failure_reason,
            "observation_complete": status == "complete",
            "outstanding_observation_ids": list(self.pending),
        }

    async def start(self):
        self.started_at = datetime.now(timezone.utc).isoformat()
        loop = asyncio.get_running_loop()
        self.telemetry = Telemetry(self.config.output_root, self.run_id, self.config.telemetry,
                                   lambda reason: loop.call_soon_threadsafe(self.fail, reason),
                                   label=self.config.node_id)
        try:
            await asyncio.to_thread(self.telemetry.start, self.manifest("starting"))
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vdb-search")
            self.runtime_threads = await loop.run_in_executor(self.executor, self._initialize_thread)
            self.dispatcher = asyncio.create_task(self.dispatch_loop(), name="vdb-dispatcher")
            self.dispatcher.add_done_callback(self._dispatcher_done)
            self.ready, self.reason = True, None
            await asyncio.to_thread(self.telemetry.write_manifest, self.manifest("running"))
            if self.config.health is not None:
                self.health_sample = snapshot(self)
                self.health_refresher = asyncio.create_task(self._refresh_health(), name="vdb-health")
                self.health_refresher.add_done_callback(self._health_refresher_done)
            if self.config.mode == "adaptive":
                self.controller_task = asyncio.create_task(run_controller(self), name="vdb-control")
                self.controller_task.add_done_callback(self._controller_done)
        except BaseException:
            self.ready, self.reason = False, "not_ready"
            self.failure_reason = "startup_failed"
            await self._cancel_background_tasks()
            if self.executor:
                self.executor.shutdown(wait=False, cancel_futures=True)
            if self.telemetry.directory is not None:
                await self.telemetry.close(self.manifest("failed"))
            raise

    def _initialize_thread(self):
        faiss.omp_set_num_threads(self.config.faiss_threads)
        return faiss.omp_get_max_threads()

    def fail(self, reason):
        if self.failure_reason is None:
            self.failure_reason = reason
            self.stop_accepting("observation_failed")
            print(f"Search node failed: {reason}", file=sys.stderr)
            if self.on_fatal:
                self.on_fatal()

    def _dispatcher_done(self, task):
        if not task.cancelled():
            error = task.exception()
            if error is not None or not self.stopped:
                self.fail("dispatcher_failed")

    def _controller_done(self, task):
        if not task.cancelled() and (task.exception() is not None or not self.stopped):
            self.fail("controller_failed")

    def _health_refresher_done(self, task):
        if not task.cancelled() and (task.exception() is not None or not self.stopped):
            self.fail("health_sampler_failed")

    async def _refresh_health(self):
        while True:
            await asyncio.sleep(self.config.health_header_refresh_s)
            # Replace the whole sample so the score, inputs, and sequence stay together.
            self.health_sample = snapshot(self)

    async def _cancel_background_tasks(self):
        tasks = [task for task in (self.health_refresher, self.controller_task, self.dispatcher) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def new_context(self):
        self.counters["received"] += 1
        return RequestContext(received_ns=self.now_ns())

    def error(self, context, code, status):
        return Reply(status, {"node_id": self.config.node_id, "service_run_id": self.run_id,
                              "request_id": context.request_id,
                              "error": {"code": code, "message": MESSAGES[code]}})

    def reject(self, context, code, status):
        reply = self.error(context, code, status or 503)
        self.finalize(context, "rejected", reply, error_code=code, http_status=status)
        return reply

    def try_submit(self, context, prepared_query):
        self.window.add_arrival(context.received_ns)
        if self.telemetry.failed.is_set():
            self.fail(self.telemetry.failure_reason)
        if not self.ready:
            return self.reject(context, self.reason or "not_ready", 503)
        if self.queue.full():
            return self.reject(context, "queue_full", 503)
        task = SearchTask(context, prepared_query, asyncio.get_running_loop().create_future())
        context.enqueued_ns = self.now_ns()
        self.queue.put_nowait(task)
        context.queue_depth_after_enqueue = self.queue.qsize()
        self.pending[context.observation_id] = task
        self.counters["admitted"] += 1
        return task

    def cancel_client(self, task, reason="disconnect"):
        context = task.context
        if context.finalized:
            return
        if not context.client_cancelled:
            context.client_cancelled = True
            context.cancellation_reason = reason
            self.counters["client_cancellations_observed"] += 1
        if task.state == "queued":
            task.state = "cancelled_before_search"
            self.finalize(context, task.state, self.error(context, "client_disconnected", 503),
                          error_code="client_disconnected", http_status=None, task=task)

    def _search(self, query, nprobe):
        started = self.now_ns()
        try:
            result = self.core.search(query, k=10, nprobe=nprobe)
            code = None
        except InvalidSearchResult:
            result, code = None, "invalid_search_result"
        except Exception:
            result, code = None, "search_failed"
        return WorkerOutcome(result, code, started, self.now_ns())

    async def dispatch_loop(self):
        while True:
            task = await self.queue.get()
            try:
                if task.context.finalized:
                    continue
                self.active = task
                task.state = "dispatched"
                context = task.context
                context.nprobe_used = self.current_nprobe
                context.policy_version_used = self.policy_version
                context.dispatched_ns = self.now_ns()
                outcome = await asyncio.get_running_loop().run_in_executor(
                    self.executor, self._search, task.prepared_query, context.nprobe_used)
                context.search_started_ns = outcome.search_started_ns
                context.search_finished_ns = outcome.search_finished_ns
                if outcome.error_code:
                    task.state = "search_error"
                    reply = self.error(context, outcome.error_code, 500)
                else:
                    task.state = "completed"
                    timing = self.timings(context)
                    context.observation_added_ns = self.now_ns()
                    self.window.add(context.search_finished_ns, timing["queue"], timing["search"],
                                    context.observation_added_ns)
                    reply = Reply(200, {"node_id": self.config.node_id, "service_run_id": self.run_id,
                                       "request_id": context.request_id, "ids": outcome.result.ids,
                                       "distances": outcome.result.distances, "nprobe": context.nprobe_used,
                                       "policy_version": context.policy_version_used,
                                       "timing_ms": timing})
                self.finalize(context, task.state, reply, error_code=outcome.error_code,
                              http_status=reply.status, task=task,
                              result_count=outcome.result.result_count if outcome.result else None)
            finally:
                self.active = None
                self.queue.task_done()

    @staticmethod
    def timings(context):
        if context.search_started_ns is None:
            return {"queue": None, "search": None, "service": None}
        queue_ms = (context.search_started_ns - context.enqueued_ns) / 1e6
        search_ms = (context.search_finished_ns - context.search_started_ns) / 1e6
        return {"queue": queue_ms, "search": search_ms, "service": queue_ms + search_ms}

    def finalize(self, context, state, reply, *, error_code, http_status, task=None, result_count=None):
        if context.finalized:
            return
        context.finalized = True
        context.terminal_ns = self.now_ns()
        counter = {"completed": "completed", "search_error": "search_errors",
                   "rejected": "rejected", "cancelled_before_search": "cancelled_before_search"}[state]
        self.counters[counter] += 1
        if state == "rejected":
            self.rejected_by_code[error_code] += 1
        # Malformed client input is not node pressure. Valid work rejected by
        # capacity, execution failures and cancellations remain visible failures.
        if state != "rejected" or error_code in {"queue_full", "not_ready", "stopping", "observation_failed"}:
            self.window.add_outcome(context.terminal_ns, state != "completed", self.timings(context)["service"])
        record = asdict(context)
        record.pop("finalized")
        record.update(state=state, error_code=error_code, http_status=http_status, result_count=result_count)
        record.update({f"{key}_ms": value for key, value in self.timings(context).items()})
        self.telemetry.emit("requests", record)
        self.pending.pop(context.observation_id, None)
        if task and not task.result_future.done():
            task.result_future.set_result(reply)

    def stop_accepting(self, reason="stopping"):
        self.ready, self.reason = False, reason

    async def stop(self):
        if self.stopped:
            return
        self.stopped = True
        self.stop_accepting()
        try:
            await asyncio.wait_for(self.queue.join(), timeout=self.config.shutdown_grace_s)
        except TimeoutError:
            self.failure_reason = self.failure_reason or "shutdown_deadline"
            for task in list(self.pending.values()):
                if task.state == "queued":
                    self.cancel_client(task, "shutdown")
            # Do not await/kill a hung native call. The CLI supervisor must exit.
        await self._cancel_background_tasks()
        if self.executor:
            self.executor.shutdown(wait=False, cancel_futures=True)
        await self.telemetry.close(self.manifest("failed" if self.failure_reason else "complete"))
