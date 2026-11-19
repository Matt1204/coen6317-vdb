"""Open-loop development traffic check for a single node, with full accounting.

No proxy or held-out evaluation queries. Results establish handoff behavior,
not final comparative research performance. Absolute planned arrivals are saved.
"""

import argparse
import asyncio
import json
import math
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx


async def workload(args, config, prepared, url, health):
    from vdb.metrics import recall_at_10
    ids = prepared["splits"]["calibration_ids"]
    vectors = {q: prepared["queries"][q].tolist() for q in ids}
    rows, pending = [], set()
    phases = [("low", args.low_seconds, args.low_qps), ("high", args.high_seconds, args.high_qps),
              ("recovery", args.low_seconds, args.low_qps)]
    offset, sequence = 0., 0
    timeout_s = max(5., args.deadline_ms / 1000 * 10)
    async with httpx.AsyncClient(timeout=timeout_s, trust_env=False,
                                 limits=httpx.Limits(max_connections=args.max_inflight, max_keepalive_connections=64)) as client:
        # Client construction is setup, not an already-missed planned arrival.
        origin = time.perf_counter()
        async def send(record, q):
            record["sent_s"] = time.perf_counter() - origin
            try:
                response = await client.post(url + "/search", json={"request_id": record["request_id"], "vector": vectors[q]})
                record["http_status"] = response.status_code
                body = response.json()
                if response.status_code == 200:
                    allowed = config.controller.candidate_nprobes if config.controller else [config.initial_nprobe]
                    if body["nprobe"] not in allowed or body["service_run_id"] != health["service_run_id"]:
                        raise ValueError("Response policy/run mismatch")
                    record.update(outcome="completed", nprobe=body["nprobe"],
                                  recall_at_10=recall_at_10(body["ids"], prepared["truth"][q]), timing_ms=body["timing_ms"])
                else:
                    record.update(outcome="http_error", error_code=body.get("error", {}).get("code"))
            except httpx.TimeoutException:
                record["outcome"] = "timeout"
            except (httpx.HTTPError, ValueError, KeyError):
                record["outcome"] = "transport_or_contract_error"
            finally:
                record["finished_s"] = time.perf_counter() - origin
                record["client_ms"] = (record["finished_s"] - record["planned_s"]) * 1000
                record["scheduler_lag_ms"] = (record["sent_s"] - record["planned_s"]) * 1000
                record["on_time"] = record["outcome"] == "completed" and record["client_ms"] <= args.deadline_ms
        for phase, duration, rate in phases:
            count = math.ceil(duration * rate)
            for position in range(count):
                planned = offset + position / rate
                delay = origin + planned - time.perf_counter()
                if delay > 0:
                    await asyncio.sleep(delay)
                elif sequence % 64 == 0:
                    # Catch up due arrivals in bounded batches. Yielding for
                    # every overdue request lets the ready queue starve the
                    # scheduler and accidentally turns load into closed-loop.
                    await asyncio.sleep(0)
                q = ids[sequence % len(ids)]
                record = {"sequence": sequence, "request_id": f"profile-{sequence}", "query_id": q,
                          "phase": phase, "planned_s": planned, "on_time": False}
                rows.append(record)
                sequence += 1
                if len(pending) >= args.max_inflight:
                    record.update(outcome="generator_capacity", sent_s=None, finished_s=time.perf_counter() - origin,
                                  client_ms=None, scheduler_lag_ms=None)
                else:
                    task = asyncio.create_task(send(record, q))
                    pending.add(task)
                    task.add_done_callback(pending.discard)
            offset += duration
        if pending:
            await asyncio.gather(*list(pending))
    return rows


def summary(rows):
    from vdb.metrics import nearest_rank
    successes = [r for r in rows if r["outcome"] == "completed"]
    # Failed requests retain infinite latency for all-outcome percentiles.
    times = sorted(r["client_ms"] if r["outcome"] == "completed" else float("inf") for r in rows)
    p95 = times[math.ceil(.95 * len(times)) - 1]
    return {"scheduled": len(rows), "completed": len(successes), "failed": len(rows) - len(successes),
            "generator_capacity": sum(r["outcome"] == "generator_capacity" for r in rows),
            "on_time_success_rate": sum(r["on_time"] for r in rows) / len(rows),
            "p95_client_ms_all_outcomes": p95 if math.isfinite(p95) else None,
            "p95_includes_failure": not math.isfinite(p95),
            "mean_recall_successful": sum(r["recall_at_10"] for r in successes) / len(successes) if successes else None,
            "p95_scheduler_lag_ms": nearest_rank([r["scheduler_lag_ms"] for r in rows if r["scheduler_lag_ms"] is not None]),
            "nprobes_observed": sorted(set(r["nprobe"] for r in successes))}


def main(args):
    from vdb.offline.artifacts import load_prepared, read_json, write_json
    from vdb.service.config import load_config
    from vdb.service.telemetry import find_service_run
    config = load_config(args.config)
    prepared = load_prepared(args.prepared)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "stage.json", {"schema_version": 1, "status": "running"})
    process = None
    console = (output / "server-console.log").open("w", encoding="utf-8")
    try:
        with socket.socket() as probe:
            probe.bind((config.http.host, config.http.port))
        process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("check_sift1m_service.py")),
                                    "--serve", str(Path(args.config).resolve())],
                                   stdin=subprocess.PIPE, stdout=console, stderr=subprocess.STDOUT, text=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        url = f"http://127.0.0.1:{config.http.port}"
        with httpx.Client(timeout=5, trust_env=False) as client:
            deadline = time.monotonic() + 90
            while True:
                if process.poll() is not None:
                    raise RuntimeError("Profile node exited; see server-console.log")
                try:
                    response = client.get(url + "/health")
                    if response.status_code == 200:
                        health = response.json()
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError("Profile node did not start")
                time.sleep(.1)
            public = client.get(url + "/config").json()
            if public["index"]["dataset_id"] != prepared["dataset"]["dataset_id"]:
                raise ValueError("Profile data/index mismatch")
        rows = asyncio.run(workload(args, config, prepared, url, health))
        text, _ = process.communicate(input="stop\n", timeout=config.shutdown_grace_s * 2 + 10)
        if process.returncode:
            raise RuntimeError("Profile node failed; see server-console.log")
        directory = find_service_run(config.output_root, health["service_run_id"])
        manifest = read_json(directory / "manifest.json")
        server_rows = [json.loads(line) for line in (directory / "requests.jsonl").read_text().splitlines()]
        decisions = [json.loads(line) for line in (directory / "control.jsonl").read_text().splitlines()]
        decisions = [decision for decision in decisions if decision.get("accepting", True)]
        if manifest["status"] != "complete" or manifest["counters"]["received"] != len(server_rows):
            raise ValueError("Incomplete server accounting")
        with (output / "requests.jsonl").open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, allow_nan=False) + "\n")
        report = {"schema_version": 1, "purpose": "development_handoff_check_not_final_evaluation",
                  "config": config.model_dump(), "schedule": vars(args), "service_run_id": health["service_run_id"],
                  "index_id": health["index_id"], "split_id": prepared["splits"]["split_id"],
                  "overall": summary(rows), "phases": {p: summary([r for r in rows if r["phase"] == p]) for p in ("low", "high", "recovery")},
                  "control_reasons": sorted(set(d["reason"] for d in decisions)),
                  "control_changes": [{k: d[k] for k in ("decision_ns", "old_nprobe", "new_nprobe", "reason")}
                                      for d in decisions if d["old_nprobe"] != d["new_nprobe"]],
                  "server_terminal_records": len(server_rows), "server_counters": manifest["counters"]}
        report["generator_capacity_limited"] = report["overall"]["generator_capacity"] > 0
        report["performance_claim_validated"] = False
        write_json(output / "report.json", report)
        write_json(output / "stage.json", {"schema_version": 1, "status": "complete"})
        print(json.dumps({"overall": report["overall"], "control_reasons": report["control_reasons"]}, indent=2))
    except BaseException as exc:
        write_json(output / "stage.json", {"schema_version": 1, "status": "failed", "error": str(exc)})
        raise
    finally:
        if process is not None and process.poll() is None:
            try:
                process.communicate(input="stop\n", timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
        console.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "prepared", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--low-qps", type=float, required=True)
    parser.add_argument("--high-qps", type=float, required=True)
    parser.add_argument("--deadline-ms", type=float, required=True)
    parser.add_argument("--low-seconds", type=float, default=4.)
    parser.add_argument("--high-seconds", type=float, default=6.)
    parser.add_argument("--max-inflight", type=int, default=512)
    args = parser.parse_args()
    if any(not math.isfinite(v) or v <= 0 for v in (args.low_qps, args.high_qps, args.deadline_ms, args.low_seconds, args.high_seconds)) or args.max_inflight < 1:
        parser.error("Rates, durations, deadline and capacity must be positive and finite")
    main(args)
