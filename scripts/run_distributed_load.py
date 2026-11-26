"""Replay held-out dataset queries through the distributed proxy."""

import argparse
import asyncio
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
import math
from multiprocessing import get_context
from pathlib import Path
import platform
from queue import SimpleQueue
import random
from threading import Thread
from time import perf_counter
from uuid import uuid4

import httpx
import numpy as np

from vdb.metrics import nearest_rank, recall_at_10


ROOT = Path(__file__).resolve().parents[1]
DATASETS = ("sift1m", "deep1m", "glove100")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def display_path(path):
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def percentile(values, fraction):
    return nearest_rank(values, fraction) if values else None


def failure_aware_percentile(rows, fraction):
    values = sorted(row["request_ms"] if row["outcome"] == "success" else math.inf for row in rows)
    value = values[math.ceil(fraction * len(values)) - 1] if values else None
    return (None, True) if value is not None and not math.isfinite(value) else (value, False)


def parse_schedule(text):
    if not text:
        return []
    phases = []
    for position, item in enumerate(text.split(","), start=1):
        try:
            rate_text, seconds_text = item.split(":", 1)
            rate = float(rate_text)
            seconds = float(seconds_text)
        except ValueError as error:
            raise argparse.ArgumentTypeError(f"Invalid schedule item {item!r}") from error
        if not math.isfinite(rate) or not math.isfinite(seconds) or rate <= 0 or seconds <= 0:
            raise argparse.ArgumentTypeError("Schedule rates and durations must be positive and finite")
        phases.append({"name": f"phase-{position}-{rate:g}rps", "rate": rate,
                       "seconds": seconds, "count": math.ceil(rate * seconds)})
    return phases


def current_run_id():
    env_path = ROOT / "deploy" / ".env"
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise SystemExit(f"Could not read deploy/.env. {error}\n")
    for line in lines:
        if line.startswith("RUN_ID="):
            run_id = line.split("=", 1)[1].strip()
            if run_id:
                return run_id
    raise SystemExit("RUN_ID is missing from deploy/.env. Run python3 scripts/prepare_run.py first.\n")


def default_output():
    run = ROOT / "runs" / current_run_id()
    if not run.is_dir():
        raise SystemExit(f"No folder runs/{current_run_id()}. Run python3 scripts/prepare_run.py first.\n")
    name = "runner"
    number = 2
    while (run / name).exists():
        name = f"runner-{number}"
        number += 1
    return run / name


def load_inputs(dataset, seed, count):
    root = ROOT / "assets" / "derived" / dataset
    index = json.loads((root / "index/index-manifest.json").read_text(encoding="utf-8"))
    splits = json.loads((root / "prepared/splits.json").read_text(encoding="utf-8"))
    queries = np.load(root / "prepared/queries.npy", mmap_mode="r")
    truth = np.load(root / "prepared/ground-truth-top10.npy", mmap_mode="r")
    evaluation_ids = list(splits["evaluation_ids"])
    random.Random(seed).shuffle(evaluation_ids)
    query_ids = []
    while len(query_ids) < count:
        query_ids.extend(evaluation_ids)
    return index, splits, queries, truth, query_ids[:count]


def status_identity(status):
    return {node["node_id"]: node.get("run_id") for node in status.get("nodes", [])}


def identity_result(before, after, expected_nodes):
    reasons = []
    if after is None:
        return False, ["post_status_unavailable"]
    if after.get("proxy_run_id") != before.get("proxy_run_id"):
        reasons.append("proxy_run_changed")
    before_nodes = status_identity(before)
    after_nodes = status_identity(after)
    if len(before_nodes) != expected_nodes or len(after_nodes) != expected_nodes:
        reasons.append("node_count_changed")
    for node_id, run_id in before_nodes.items():
        if run_id is None or after_nodes.get(node_id) != run_id:
            reasons.append(f"node_run_changed:{node_id}")
    return not reasons, reasons


def summary_rows(rows, deadline_ms=None):
    successes = [row for row in rows if row["outcome"] == "success"]
    attempted = [row for row in rows if row["sent_s"] is not None]
    successful_latency = [row["request_ms"] for row in successes]
    successful_e2e = [row["completion_lateness_ms"] for row in successes]
    all_p95, p95_includes_failure = failure_aware_percentile(rows, 0.95)
    summary = {
        "planned_requests": len(rows),
        "attempted_requests": len(attempted),
        "completed_requests": len(successes),
        "generator_capacity_drops": sum(row["outcome"] == "generator_capacity" for row in rows),
        "failed_requests": len(rows) - len(successes),
        "scheduled": len(rows),
        "completed": len(successes),
        "failed": len(rows) - len(successes),
        "success_rate": len(successes) / len(rows) if rows else None,
        "mean_recall_successful": (
            sum(row["recall_at_10"] for row in successes) / len(successes) if successes else None
        ),
        "e2e_success_ms_p50": percentile(successful_e2e, 0.50),
        "e2e_success_ms_p95": percentile(successful_e2e, 0.95),
        "e2e_success_ms_p99": percentile(successful_e2e, 0.99),
        "client_ms_p50": percentile(successful_latency, 0.50),
        "client_ms_p95": percentile(successful_latency, 0.95),
        "client_ms_p99": percentile(successful_latency, 0.99),
        "client_processing_ms_p95": percentile(
            [row["client_processing_ms"] for row in attempted], 0.95
        ),
        "client_ms_p95_all_outcomes": all_p95,
        "p95_includes_failure": p95_includes_failure,
        "scheduler_lag_ms_p95": percentile([row["scheduler_lag_ms"] for row in attempted], 0.95),
        "scheduler_lag_ms_p99": percentile([row["scheduler_lag_ms"] for row in attempted], 0.99),
        "completion_lateness_ms_p95": percentile(
            [row["completion_lateness_ms"] for row in attempted], 0.95
        ),
        "http_status_counts": dict(Counter(str(row["http_status"]) for row in rows)),
        "outcome_counts": dict(Counter(row["outcome"] for row in rows)),
        "failure_counts": dict(Counter(
            row.get("error_code") or row["outcome"] for row in rows if row["outcome"] != "success"
        )),
        "replies_by_node": dict(Counter(row["node_id"] for row in successes)),
        "nprobe_counts": dict(Counter(str(row["nprobe"]) for row in successes)),
    }
    if deadline_ms is not None:
        on_time = [row for row in successes if row["completion_lateness_ms"] <= deadline_ms]
        on_time_recall = sum(row["recall_at_10"] for row in on_time)
        summary.update(
            on_time_successes=len(on_time),
            on_time_success_rate=len(on_time) / len(rows) if rows else None,
            mean_recall_on_time=on_time_recall / len(on_time) if on_time else None,
            useful_recall=on_time_recall / len(rows) if rows else None,
        )
    return summary


class JsonlSink:
    def __init__(self, path):
        self.queue = SimpleQueue()
        self.error = None
        stream = Path(path).open("x", encoding="utf-8")
        self.writer = Thread(target=self._write_rows, args=(stream,), name="runner-jsonl")
        try:
            self.writer.start()
        except BaseException:
            stream.close()
            raise

    def emit(self, row):
        if self.error is None:
            self.queue.put(row)

    def _write_rows(self, stream):
        try:
            with stream:
                for count, row in enumerate(iter(self.queue.get, None), start=1):
                    stream.write(json.dumps(row, allow_nan=False) + "\n")
                    if count % 128 == 0:
                        stream.flush()
        except Exception as error:
            self.error = error

    def close(self):
        self.queue.put(None)
        self.writer.join()
        if self.error is not None:
            raise self.error


def encode_vectors(queries, query_ids):
    return {
        query_id: json.dumps(
            queries[query_id].tolist(), separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
        for query_id in set(query_ids)
    }


async def closed_loop(args, queries, truth, query_ids, output_file):
    prefix = uuid4().hex
    work = iter(enumerate(query_ids, start=1))
    vectors = encode_vectors(queries, query_ids)
    rows = []
    limits = httpx.Limits(max_connections=args.concurrency,
                          max_keepalive_connections=args.concurrency)
    timeout = httpx.Timeout(args.request_timeout_s, connect=min(2.0, args.request_timeout_s))
    sink = JsonlSink(output_file)
    try:
        async with httpx.AsyncClient(base_url=args.proxy_url, timeout=timeout, limits=limits,
                                     headers={"Content-Type": "application/json"},
                                     trust_env=False) as client:
            async def send_one():
                for ordinal, query_id in work:
                    request_id = f"dist-{prefix}-{ordinal:06d}"
                    now = perf_counter()
                    row = await send_query(
                        client, vectors[query_id], truth, query_id, request_id, "baseline", origin,
                        planned_s=now - origin, worker_id=0,
                    )
                    rows.append(row)
                    sink.emit(row)

            origin = perf_counter()
            await asyncio.gather(*(send_one() for _ in range(args.concurrency)))
    finally:
        sink.close()
    return rows


async def reserve_send_time(send_times, limit):
    while len(send_times) == limit:
        remaining = 1 - (perf_counter() - send_times[0])
        if remaining > 0:
            await asyncio.sleep(remaining)
        else:
            send_times.popleft()
    started = perf_counter()
    send_times.append(started)
    return started


async def scheduled_worker(args, queries, truth, query_ids, phases, prefix, start_clock, output_file):
    rows = []
    pending = set()
    worker_index = getattr(args, "worker_index", 0)
    vectors = encode_vectors(queries, (
        query_ids[(phase["sequence_start"] + position) % len(query_ids)]
        for phase in phases
        for position in range(worker_index, phase["count"], args.processes)
    ))
    send_times = deque()
    send_limit = None
    if args.max_send_rps is not None:
        # Worker budgets add up to the cap without shared state across processes.
        share, remainder = divmod(args.max_send_rps, args.processes)
        send_limit = share + (worker_index < remainder)
    limits = httpx.Limits(max_connections=args.max_inflight_per_process,
                          max_keepalive_connections=min(128, args.max_inflight_per_process))
    timeout = httpx.Timeout(args.request_timeout_s, connect=min(2.0, args.request_timeout_s))
    sink = JsonlSink(output_file)

    def record(row):
        rows.append(row)
        sink.emit(row)

    try:
        async with httpx.AsyncClient(base_url=args.proxy_url, timeout=timeout, limits=limits,
                                     headers={"Content-Type": "application/json"},
                                     trust_env=False) as client:
            origin = start_clock()

            async def execute(query_id, request_id, phase, planned):
                started = await reserve_send_time(send_times, send_limit) if send_limit else None
                record(await send_query(
                    client, vectors[query_id], truth, query_id, request_id, phase, origin,
                    planned_s=planned, worker_id=worker_index, started=started,
                ))

            def finished(task):
                pending.discard(task)

            offset = 0.0
            for phase in phases:
                positions = range(worker_index, phase["count"], args.processes)
                for local_position, global_position in enumerate(positions):
                    planned = offset + global_position / phase["rate"]
                    delay = origin + planned - perf_counter()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    elif local_position % 64 == 0:
                        await asyncio.sleep(0)

                    sequence = phase["sequence_start"] + global_position
                    query_id = query_ids[sequence % len(query_ids)]
                    request_id = f"dist-{prefix}-{sequence + 1:06d}"
                    if len(pending) >= args.max_inflight_per_process:
                        now_s = perf_counter() - origin
                        record({
                            "schema_version": 2, "worker_id": worker_index,
                            "request_id": request_id, "query_id": query_id,
                            "phase": phase["name"], "planned_s": planned,
                            "sent_s": None, "finished_s": now_s, "recorded_s": now_s,
                            "scheduler_lag_ms": None, "request_ms": None,
                            "client_processing_ms": None,
                            "completion_lateness_ms": (now_s - planned) * 1000,
                            "elapsed_ms": None, "outcome": "generator_capacity",
                            "http_status": None, "node_id": None, "service_run_id": None,
                            "nprobe": None, "neighbor_ids": None, "recall_at_10": None,
                            "error_code": None,
                        })
                    else:
                        task = asyncio.create_task(execute(
                            query_id, request_id, phase["name"], planned
                        ))
                        pending.add(task)
                        task.add_done_callback(finished)
                offset += phase["seconds"]
            if pending:
                await asyncio.gather(*list(pending))
    finally:
        sink.close()
    return rows


def schedule_start():
    return perf_counter() + 0.05


def initialize_worker_start(ready, start):
    global _worker_ready, _worker_start
    _worker_ready, _worker_start = ready, start


def shared_schedule_start():
    # Start the trace after every worker has prepared its vectors and HTTP client.
    if _worker_ready.wait() == 0:
        _worker_start.value = schedule_start()
    _worker_ready.wait()
    return _worker_start.value


def scheduled_worker_entry(args, query_count, phases, prefix, output_file):
    try:
        _, _, queries, truth, query_ids = load_inputs(args.dataset, args.seed, query_count)
        asyncio.run(scheduled_worker(
            args, queries, truth, query_ids, phases, prefix, shared_schedule_start, output_file,
        ))
    except BaseException:
        _worker_ready.abort()
        raise


def scheduled_multiprocess(args, query_ids, phases, worker_files):
    prefix = uuid4().hex
    context = get_context()
    ready = context.Barrier(args.processes, timeout=30)
    start = context.Value("d", 0.0, lock=False)
    with ProcessPoolExecutor(max_workers=args.processes, mp_context=context,
                             initializer=initialize_worker_start, initargs=(ready, start)) as executor:
        futures = []
        for index, output_file in enumerate(worker_files):
            worker_args = argparse.Namespace(**vars(args))
            worker_args.worker_index = index
            futures.append(executor.submit(
                scheduled_worker_entry, worker_args, len(query_ids), phases, prefix, output_file,
            ))
        for future in futures:
            future.result()
    rows = []
    for path in worker_files:
        rows.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
    return rows


async def send_query(client, vector_json, truth, query_id, request_id, phase, origin,
                     planned_s, worker_id, started=None):
    if started is None:
        started = perf_counter()
    sent_s = started - origin
    row = {
        "schema_version": 2, "worker_id": worker_id, "request_id": request_id,
        "query_id": query_id, "phase": phase, "planned_s": planned_s,
        "sent_s": sent_s, "finished_s": None, "recorded_s": None,
        "scheduler_lag_ms": (sent_s - planned_s) * 1000,
        "request_ms": None, "client_processing_ms": None,
        "completion_lateness_ms": None, "elapsed_ms": None,
        "outcome": None, "http_status": None, "node_id": None,
        "service_run_id": None, "nprobe": None, "neighbor_ids": None,
        "recall_at_10": None, "error_code": None,
    }
    request_finished = None
    try:
        payload = b'{"request_id":"' + request_id.encode("ascii") + b'","vector":' + vector_json + b"}"
        response = await client.post("/search", content=payload)
        request_finished = perf_counter()
        row["http_status"] = response.status_code
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("Response body is not an object")
        row["node_id"] = response.headers.get("x-proxy-node")
        row["service_run_id"] = response.headers.get("x-node-run-id")
        row["nprobe"] = body.get("nprobe")
        row["neighbor_ids"] = body.get("ids")
        row["error_code"] = body.get("error", {}).get("code")
        valid_success = (
            response.status_code == 200 and body.get("request_id") == request_id
            and row["node_id"] is not None and row["service_run_id"] is not None
            and isinstance(row["neighbor_ids"], list) and len(row["neighbor_ids"]) == 10
            and type(row["nprobe"]) is int
        )
        if valid_success:
            row["outcome"] = "success"
            row["recall_at_10"] = recall_at_10(row["neighbor_ids"], truth[query_id])
        elif response.status_code == 200:
            row["outcome"] = "transport_or_contract_error"
            row["error_code"] = "invalid_response"
            row["error"] = "Invalid successful response contract"
        else:
            row["outcome"] = "http_error"
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as error:
        request_finished = request_finished or perf_counter()
        row["outcome"] = "transport_or_contract_error"
        if isinstance(error, httpx.TimeoutException):
            row["error_code"] = "client_timeout"
        elif isinstance(error, httpx.HTTPError):
            row["error_code"] = "transport_error"
        else:
            row["error_code"] = "invalid_response"
        row["error"] = str(error)
    finally:
        request_finished = request_finished or perf_counter()
        recorded = perf_counter()
        row["finished_s"] = request_finished - origin
        row["recorded_s"] = recorded - origin
        row["request_ms"] = (request_finished - started) * 1000
        row["client_processing_ms"] = (recorded - request_finished) * 1000
        row["completion_lateness_ms"] = (row["finished_s"] - planned_s) * 1000
        row["elapsed_ms"] = row["request_ms"]
    return row


def phase_summary(rows, schedule, deadline_ms=None):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["phase"]].append(row)
    result = {}
    phase_end_s = 0.0
    for phase in schedule:
        name, seconds = phase["name"], phase["seconds"]
        group = grouped[name]
        summary = summary_rows(group, deadline_ms)
        if seconds is not None:
            phase_end_s += seconds
            completed = sum(
                row["outcome"] == "success" and row["finished_s"] < phase_end_s for row in group
            )
            summary.update(
                completed_in_phase=completed,
                completed_after_phase=summary["completed_requests"] - completed,
                success_rps_in_phase=completed / seconds,
            )
        result[name] = summary
    return result


def fetch_status(proxy_url):
    with httpx.Client(base_url=proxy_url, timeout=5, trust_env=False) as client:
        return client.get("/status").raise_for_status().json()


def merge_worker_files(rows, worker_files, target):
    rows.sort(key=lambda row: (row["finished_s"] if row["finished_s"] is not None else math.inf,
                               row["request_id"]))
    with target.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, allow_nan=False) + "\n")
    for path in worker_files:
        path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", type=Path, help="new folder for this run's client logs")
    parser.add_argument("--scenario", required=True, help="short scenario label, such as baseline")
    parser.add_argument("--dataset", choices=DATASETS, default="sift1m")
    parser.add_argument("--proxy-url", default="http://127.0.0.1:9000")
    parser.add_argument("--expected-nodes", type=int, default=3)
    parser.add_argument("--count", type=int, default=2000, help="closed-loop request count")
    parser.add_argument("--concurrency", type=int, default=24, help="closed-loop workers")
    parser.add_argument("--schedule", type=parse_schedule, default=[], help="comma-separated rate:seconds phases")
    parser.add_argument("--max-inflight-per-process", "--max-inflight",
                        dest="max_inflight_per_process", type=int, default=512)
    parser.add_argument("--processes", type=int, default=1, help="sharded scheduled-load processes")
    parser.add_argument("--max-send-rps", type=int, help="cap aggregate scheduled sends per rolling second")
    parser.add_argument("--deadline-ms", type=float, help="also report metrics for an explicit deadline")
    parser.add_argument("--request-timeout-s", type=float, default=1.0)
    parser.add_argument("--max-scheduler-lag-p95-ms", type=float, default=5.0)
    parser.add_argument("--max-scheduler-lag-p99-ms", type=float, default=100.0)
    parser.add_argument("--seed", type=int, default=20261121)
    args = parser.parse_args()
    args.output = args.output or default_output()

    if (args.count < 1 or args.concurrency < 1 or args.max_inflight_per_process < 1
            or args.processes < 1 or args.expected_nodes < 1):
        parser.error("Counts and connection limits must be positive")
    if args.max_send_rps is not None:
        if not args.schedule or args.max_send_rps < args.processes:
            parser.error("--max-send-rps requires a schedule and at least one send/s per process")
        if any(phase["rate"] > args.max_send_rps for phase in args.schedule):
            parser.error("Scheduled rates must be at most --max-send-rps")
    if args.deadline_ms is not None and (not math.isfinite(args.deadline_ms) or args.deadline_ms <= 0):
        parser.error("Deadline must be positive and finite")
    if not math.isfinite(args.request_timeout_s) or args.request_timeout_s <= 0:
        parser.error("Request timeout must be positive and finite")
    lag_limits = (args.max_scheduler_lag_p95_ms, args.max_scheduler_lag_p99_ms)
    if any(not math.isfinite(value) or value <= 0 for value in lag_limits):
        parser.error("Scheduler lag limits must be positive and finite")
    expected = sum(phase["count"] for phase in args.schedule) if args.schedule else args.count

    try:
        index, splits, queries, truth, query_ids = load_inputs(args.dataset, args.seed, expected)
        status_before = fetch_status(args.proxy_url)
    except (OSError, ValueError, KeyError, httpx.HTTPError) as error:
        parser.exit(1, f"Could not prepare the distributed run. {error}\n")

    if not status_before["ready"] or status_before["up_nodes"] != args.expected_nodes:
        parser.exit(1, f"Wait for {args.expected_nodes} search nodes at {args.proxy_url}/status.\n")
    if status_before["index_id"] != index["index_id"]:
        parser.exit(1, "The running proxy is using a different index.\n")
    if splits["dataset_id"] != index["dataset_id"]:
        parser.exit(1, "The local query split and index belong to different dataset builds.\n")

    try:
        args.output.mkdir(parents=True)
    except OSError as error:
        parser.exit(1, f"Use a new folder for client logs. {error}\n")

    schedule = args.schedule or [{"name": "baseline", "rate": None,
                                  "seconds": None, "count": args.count}]
    sequence_start = 0
    for phase in schedule:
        phase["sequence_start"] = sequence_start
        sequence_start += phase["count"]
    worker_count = args.processes if args.schedule else 1
    worker_files = [args.output / f".worker-{index}.jsonl" for index in range(worker_count)]
    config = {
        "schema_version": 2, "scenario": args.scenario, "started_at_utc": utc_now(),
        "python": platform.python_version(), "platform": platform.platform(),
        "dataset": args.dataset, "proxy_url": args.proxy_url,
        "policy": status_before["policy"], "proxy_run_id": status_before["proxy_run_id"],
        "node_run_ids": status_identity(status_before), "expected_nodes": args.expected_nodes,
        "index_id": status_before["index_id"], "split_id": splits["split_id"],
        "seed": args.seed, "deadline_ms": args.deadline_ms,
        "request_timeout_s": args.request_timeout_s,
        "max_scheduler_lag_p95_ms": args.max_scheduler_lag_p95_ms,
        "max_scheduler_lag_p99_ms": args.max_scheduler_lag_p99_ms,
        "arrival_mode": "scheduled" if args.schedule else "closed_loop",
        "count": expected, "concurrency": args.concurrency if not args.schedule else None,
        "max_inflight_per_process": args.max_inflight_per_process,
        "max_inflight_total": args.max_inflight_per_process * worker_count,
        "max_inflight": args.max_inflight_per_process,
        "max_send_rps": args.max_send_rps,
        "processes": worker_count, "schedule": schedule, "status_before": status_before,
    }
    write_json(args.output / "config.json", config)
    manifest = {
        "schema_version": 2, "status": "running", "scenario": args.scenario,
        "started_at_utc": config["started_at_utc"], "finished_at_utc": None,
        "planned_requests": expected, "attempted_requests": 0, "written_rows": 0,
        "identity_stable": None, "invalid_reasons": [], "failure_reason": None,
    }
    write_json(args.output / "manifest.json", manifest)

    print(f"Sending {expected} {args.dataset} queries to {args.proxy_url} "
          f"with {status_before['policy']} routing ({config['arrival_mode']}).", flush=True)
    started = perf_counter()
    try:
        if args.schedule and args.processes > 1:
            rows = scheduled_multiprocess(args, query_ids, args.schedule, worker_files)
        elif args.schedule:
            rows = asyncio.run(scheduled_worker(
                args, queries, truth, query_ids, args.schedule, uuid4().hex,
                schedule_start, worker_files[0],
            ))
        else:
            rows = asyncio.run(closed_loop(args, queries, truth, query_ids, worker_files[0]))
        elapsed_s = perf_counter() - started
        try:
            status_after = fetch_status(args.proxy_url)
        except (ValueError, httpx.HTTPError):
            status_after = None
        identity_stable, invalid_reasons = identity_result(
            status_before, status_after, args.expected_nodes
        )
        overall = summary_rows(rows, args.deadline_ms)
        phases = phase_summary(rows, schedule, args.deadline_ms)
        if overall["generator_capacity_drops"]:
            invalid_reasons.append("generator_capacity")
        if overall["planned_requests"] != expected:
            invalid_reasons.append("planned_count_mismatch")
        for phase, phase_values in phases.items():
            if (phase_values["scheduler_lag_ms_p95"] is not None
                    and phase_values["scheduler_lag_ms_p95"] > args.max_scheduler_lag_p95_ms):
                invalid_reasons.append(f"scheduler_lag_p95:{phase}")
            if (phase_values["scheduler_lag_ms_p99"] is not None
                    and phase_values["scheduler_lag_ms_p99"] > args.max_scheduler_lag_p99_ms):
                invalid_reasons.append(f"scheduler_lag_p99:{phase}")
        summary = {
            "schema_version": 2, "scenario": args.scenario,
            "started_at_utc": config["started_at_utc"], "finished_at_utc": utc_now(),
            "planned_requests": overall["planned_requests"],
            "attempted_requests": overall["attempted_requests"],
            "completed_requests": overall["completed_requests"],
            "generator_capacity_drops": overall["generator_capacity_drops"],
            "sent_searches": overall["attempted_requests"],
            "successful_top_10_replies": overall["completed_requests"],
            "http_status_counts": overall["http_status_counts"],
            "replies_by_node": overall["replies_by_node"],
            "policy": status_before["policy"], "proxy_run_id": status_before["proxy_run_id"],
            "index_id": status_before["index_id"], "split_id": splits["split_id"],
            "arrival_mode": config["arrival_mode"], "concurrency": config["concurrency"],
            "schedule": config["schedule"], "deadline_ms": args.deadline_ms,
            "elapsed_s": round(elapsed_s, 3), "identity_stable": identity_stable,
            "invalid_reasons": invalid_reasons, "status_after": status_after,
            "overall": overall, "phases": phases,
        }
        merge_worker_files(rows, worker_files, args.output / "sent-requests.jsonl")
        write_json(args.output / "summary.json", summary)
        manifest.update(status="complete", finished_at_utc=summary["finished_at_utc"],
                        attempted_requests=overall["attempted_requests"], written_rows=len(rows),
                        identity_stable=identity_stable, invalid_reasons=invalid_reasons)
        write_json(args.output / "manifest.json", manifest)
    except BaseException as error:
        written_rows = 0
        attempted_requests = 0
        merged = args.output / "sent-requests.jsonl"
        record_files = [merged] if merged.exists() else worker_files
        for path in record_files:
            if path.exists():
                try:
                    with path.open(encoding="utf-8") as stream:
                        for line in stream:
                            written_rows += 1
                            try:
                                attempted_requests += json.loads(line)["sent_s"] is not None
                            except (ValueError, KeyError):
                                continue
                except OSError:
                    pass
        manifest.update(status="failed", finished_at_utc=utc_now(),
                        attempted_requests=attempted_requests, written_rows=written_rows,
                        failure_reason=f"{type(error).__name__}: {error}")
        write_json(args.output / "manifest.json", manifest)
        raise

    recall_text = (f"{overall['mean_recall_successful']:.4f}"
                   if overall["mean_recall_successful"] is not None else "n/a")
    e2e_p95 = overall["e2e_success_ms_p95"]
    e2e_text = f"{e2e_p95:.1f} ms" if e2e_p95 is not None else "n/a"
    on_time = overall.get("on_time_success_rate")
    deadline_text = f", on-time {on_time:.1%}" if on_time is not None else ""
    print(f"{overall['completed_requests']}/{expected} searches succeeded, "
          f"p95 end-to-end {e2e_text}, Recall@10 {recall_text}{deadline_text}. "
          f"Results in {display_path(args.output)}/summary.json", flush=True)
    return 0 if not invalid_reasons else 1


if __name__ == "__main__":
    raise SystemExit(main())
