import asyncio
import json
import threading

from vdb.service.execution import ServiceRuntime
from vdb.service.models import Reply
from vdb.service.status import snapshot


class GateCore:
    def __init__(self, core):
        self.core, self.manifest = core, core.manifest
        self.entered, self.release = threading.Event(), threading.Event()
        self.calls = []
        self.threads = []

    def search(self, query, *, k, nprobe):
        self.calls.append((float(query[0, 0]), nprobe))
        self.threads.append(threading.get_ident())
        self.entered.set()
        if not self.release.wait(timeout=5):
            raise RuntimeError("test gate timed out")
        return self.core.search(query, k=k, nprobe=nprobe)


async def test_fifo_overflow_snapshot_and_cancellation(config, core):
    gate = GateCore(core)
    runtime = ServiceRuntime(config, gate)
    await runtime.start()
    def submit(value):
        context = runtime.new_context()
        context.request_id = str(value)
        return runtime.try_submit(context, core.prepare_query([value] * 8))
    try:
        first = submit(1)
        assert await asyncio.to_thread(gate.entered.wait, 2)
        second, third = submit(2), submit(3)
        rejected = submit(4)
        assert isinstance(rejected, Reply) and rejected.status == 503
        assert rejected.body["error"]["code"] == "queue_full"
        status = snapshot(runtime)
        assert status["queue_depth"] == 2 and status["worker_busy"]
        assert status["oldest_waiting_ms"] is not None
        runtime.cancel_client(second)
        assert runtime.queue.qsize() == 2  # canceled slot remains until dispatch
        runtime.current_nprobe = 1  # exercise dispatch boundary, not HTTP control
        gate.release.set()
        assert (await first.result_future).body["nprobe"] == 8
        assert (await third.result_future).body["nprobe"] == 1
        await runtime.queue.join()
        assert gate.calls == [(1.0, 8), (3.0, 1)]
        assert len(set(gate.threads)) == 1
        assert runtime.counters["admitted"] == 3
        assert runtime.counters["completed"] == 2
        assert runtime.counters["cancelled_before_search"] == 1
    finally:
        gate.release.set()
        await runtime.stop()
    records = [json.loads(line) for line in (runtime.telemetry.directory / "requests.jsonl").read_text().splitlines()]
    assert len(records) == 4
    assert len({r["observation_id"] for r in records}) == 4
    assert runtime.counters["received"] == runtime.counters["admitted"] + runtime.counters["rejected"]


async def test_disconnect_after_dispatch_still_completes(config, core):
    gate = GateCore(core)
    runtime = ServiceRuntime(config, gate)
    await runtime.start()
    try:
        task = runtime.try_submit(runtime.new_context(), core.prepare_query([1] * 8))
        assert await asyncio.to_thread(gate.entered.wait, 2)
        runtime.cancel_client(task)
        assert not task.context.finalized
        gate.release.set()
        assert (await task.result_future).status == 200
        assert runtime.window.snapshot(runtime.now_ns())["sample_count"] == 1
        assert runtime.counters["client_cancellations_observed"] == 1
    finally:
        gate.release.set()
        await runtime.stop()


async def test_failed_search_does_not_stop_worker(config, core):
    class FailsOnce:
        manifest = core.manifest
        def search(self, query, **kwargs):
            if query[0, 0] == 0:
                raise RuntimeError("private details")
            return core.search(query, **kwargs)
    runtime = ServiceRuntime(config, FailsOnce())
    await runtime.start()
    try:
        one = runtime.try_submit(runtime.new_context(), core.prepare_query([0] * 8))
        two = runtime.try_submit(runtime.new_context(), core.prepare_query([1] * 8))
        assert (await one.result_future).body["error"]["code"] == "search_failed"
        assert (await two.result_future).status == 200
        assert runtime.window.snapshot(runtime.now_ns())["sample_count"] == 1
    finally:
        await runtime.stop()
