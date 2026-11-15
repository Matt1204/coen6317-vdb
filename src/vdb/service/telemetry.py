"""One bounded writer thread; logging failure makes the run incomplete."""

import asyncio
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
import queue
import threading
import time


class Telemetry:
    def __init__(self, root, run_id, config, on_failure):
        self.directory = Path(root) / run_id
        self.run_id = run_id
        self.config = config
        self.on_failure = on_failure
        self.queue = queue.Queue(maxsize=config.buffer_records)
        self.failed = threading.Event()
        self.stop = threading.Event()
        self.failure_reason = None
        self.sequence = 0
        self.thread = None
        self.closed = False

    def write_manifest(self, manifest):
        temporary = self.directory / "manifest.json.tmp"
        temporary.write_text(json.dumps(manifest, indent=2, allow_nan=False), "utf-8")
        temporary.replace(self.directory / "manifest.json")

    def start(self, manifest):
        self.directory.mkdir(parents=True, exist_ok=False)
        # Open all files synchronously during startup, before readiness.
        for kind in ("requests", "control", "state"):
            (self.directory / f"{kind}.jsonl").touch(exist_ok=False)
        self.write_manifest(manifest)
        self.thread = threading.Thread(target=self._write, name="vdb-telemetry", daemon=True)
        self.thread.start()

    def fail(self, reason):
        if not self.failed.is_set():
            self.failure_reason = reason
            self.failed.set()
            self.on_failure(reason)

    def emit(self, kind, record):
        if self.failed.is_set() or self.closed:
            return False
        self.sequence += 1
        snapshot = deepcopy(record)
        snapshot.update(schema_version=1, service_run_id=self.run_id, event_seq=self.sequence)
        try:
            self.queue.put_nowait((kind, snapshot))
        except queue.Full:
            self.fail("telemetry_buffer_full")
            return False
        return True

    def _write(self):
        try:
            with ExitStack() as stack:
                files = {kind: stack.enter_context((self.directory / f"{kind}.jsonl").open(
                    "a", encoding="utf-8")) for kind in ("requests", "control", "state")}
                last_flush, pending = time.monotonic(), 0
                while not self.stop.is_set() or not self.queue.empty():
                    timeout = max(0.001, self.config.flush_interval_s - (time.monotonic() - last_flush))
                    try:
                        kind, record = self.queue.get(timeout=timeout)
                    except queue.Empty:
                        pass
                    else:
                        try:
                            files[kind].write(json.dumps(record, allow_nan=False) + "\n")
                            pending += 1
                        finally:
                            self.queue.task_done()
                    if (pending >= self.config.batch_records
                            or time.monotonic() - last_flush >= self.config.flush_interval_s):
                        for stream in files.values():
                            stream.flush()
                        last_flush, pending = time.monotonic(), 0
        except Exception as exc:
            self.fail(f"telemetry_write_failed: {type(exc).__name__}")

    async def close(self, manifest):
        self.closed = True
        self.stop.set()
        if self.thread:
            await asyncio.to_thread(self.thread.join)
        if self.failed.is_set():
            manifest.update(status="failed", observation_complete=False,
                            failure_reason=self.failure_reason)
        try:
            await asyncio.to_thread(self.write_manifest, manifest)
        except OSError:
            self.fail("final_manifest_write_failed")
