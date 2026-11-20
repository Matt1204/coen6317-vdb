"""One bounded writer thread; logging failure makes the run incomplete."""

import asyncio
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime
from itertools import count
import json
import logging
from pathlib import Path
import queue
import re
import threading
import time

from vdb.local_time import montreal_stamp


def find_service_run(root, run_id) -> Path:
    for path in Path(root).glob("*/manifest.json"):
        try:
            manifest = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and manifest.get("service_run_id") == run_id:
            return path.parent
    raise FileNotFoundError(f"No manifest for service run {run_id} under {root}")


class Telemetry:
    kinds = ("requests", "control")
    run_id_field = "service_run_id"

    def __init__(self, root, run_id, config, on_failure, *, label="node"):
        self.root = Path(root)
        self.label = re.sub(r"[^a-zA-Z0-9_-]+", "-", label).strip("-") or "node"
        self.directory: Path | None = None
        self.run_id = run_id
        self.config = config
        self.on_failure = on_failure
        self.queue = queue.Queue(maxsize=config.buffer_records)
        self.failed = threading.Event()
        self.stop = threading.Event()
        self.failure_reason = None
        self.sequence = 0
        self.written = Counter()
        self.thread = None
        self.closed = False

    def write_manifest(self, manifest):
        # Readers see a whole manifest while the writer prepares the next version.
        temporary = self.directory / "manifest.json.tmp"
        temporary.write_text(json.dumps(manifest, indent=2, allow_nan=False), "utf-8")
        temporary.replace(self.directory / "manifest.json")

    def start(self, manifest):
        started = datetime.fromisoformat(manifest["started_at_utc"])
        stem = f"{self.label}-{montreal_stamp(started)}"
        self.root.mkdir(parents=True, exist_ok=True)
        for attempt in count(1):
            directory = self.root / (stem if attempt == 1 else f"{stem}-{attempt}")
            try:
                directory.mkdir()
            except FileExistsError:
                # Two starts can share a timestamp. Each needs its own directory.
                continue
            self.directory = directory
            break
        stack = ExitStack()
        try:
            # Open every log before startup completes. The writer closes the files.
            files = {kind: stack.enter_context((self.directory / f"{kind}.jsonl").open(
                "x", encoding="utf-8")) for kind in self.kinds}
            self.write_manifest(manifest)
            thread = threading.Thread(target=self._write, args=(stack, files), name="vdb-telemetry", daemon=True)
            thread.start()
        except BaseException:
            stack.close()
            raise
        self.thread = thread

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
        snapshot.update(schema_version=1, event_seq=self.sequence)
        snapshot[self.run_id_field] = self.run_id
        try:
            # A full log queue fails the run without making searches wait on disk.
            self.queue.put_nowait((kind, snapshot))
        except queue.Full:
            self.fail("telemetry_buffer_full")
            return False
        return True

    def _write(self, stack, files):
        try:
            with stack:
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
                            self.written[kind] += 1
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

    async def drain(self):
        self.closed = True
        self.stop.set()
        if self.thread:
            await asyncio.to_thread(self.thread.join)

    async def finalize(self, manifest):
        if self.failed.is_set():
            manifest.update(status="failed", observation_complete=False,
                            failure_reason=self.failure_reason)
        try:
            await asyncio.to_thread(self.write_manifest, manifest)
        except OSError:
            logging.getLogger(__name__).exception("Could not write run manifest in %s", self.directory)
            self.fail("final_manifest_write_failed")

    async def close(self, manifest):
        await self.drain()
        await self.finalize(manifest)
