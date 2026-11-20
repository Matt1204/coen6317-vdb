"""Send one normal-scenario run of 500 held-out SIFT1M queries to a local proxy."""

import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
PROXY_URL = "http://127.0.0.1:9000"
REQUEST_COUNT = 500
CONCURRENCY = 24
SIFT = ROOT / "assets/derived/sift1m"


async def send_500_requests(queries, query_ids, log):
    prefix = uuid4().hex
    work = iter(enumerate(query_ids, start=1))
    limits = httpx.Limits(max_connections=CONCURRENCY, max_keepalive_connections=CONCURRENCY)
    statuses = Counter()
    routes = Counter()
    successes = 0
    async with httpx.AsyncClient(base_url=PROXY_URL, timeout=5, limits=limits, trust_env=False) as client:
        async def send_until_done():
            nonlocal successes
            for ordinal, query_id in work:
                request_id = f"search-{prefix}-{ordinal:04d}"
                payload = {"request_id": request_id, "vector": queries[query_id].tolist()}
                row = {"request_id": request_id, "query_id": query_id, "http_status": None}
                started = perf_counter()
                try:
                    response = await client.post("/search", json=payload)
                    row["http_status"] = response.status_code
                    body = response.json()
                    row.update(
                        reply_request_id=body.get("request_id"),
                        node_id=response.headers.get("x-proxy-node"),
                        service_run_id=response.headers.get("x-node-run-id"),
                        nprobe=body.get("nprobe"),
                        neighbor_ids=body.get("ids"),
                        error_code=body.get("error", {}).get("code"),
                    )
                    if (response.status_code == 200 and row["reply_request_id"] == request_id
                            and row["node_id"] and len(row["neighbor_ids"] or []) == 10):
                        successes += 1
                        routes[row["node_id"]] += 1
                except (httpx.HTTPError, ValueError) as error:
                    row["error"] = str(error)
                row["elapsed_ms"] = (perf_counter() - started) * 1000
                statuses[str(row["http_status"])] += 1
                log.write(json.dumps(row) + "\n")

        # Each worker takes another query as soon as its current request finishes.
        await asyncio.gather(*(send_until_done() for _ in range(CONCURRENCY)))
    return successes, statuses, routes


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


def next_output_dir(run_id):
    run = ROOT / "runs" / run_id
    if not run.is_dir():
        raise SystemExit(
            f"No folder runs/{run_id}. Run python3 scripts/prepare_run.py before sending requests.\n"
        )
    name = "sent-searches"
    number = 2
    while (run / name).exists():
        name = f"sent-searches-{number}"
        number += 1
    return run / name


def display_path(path):
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output",
        nargs="?",
        type=Path,
        help="new folder for this client log. Omit to write runs/<RUN_ID>/sent-searches",
    )
    args = parser.parse_args()
    output = args.output if args.output is not None else next_output_dir(current_run_id())

    try:
        index = json.loads((SIFT / "index/index-manifest.json").read_text(encoding="utf-8"))
        splits = json.loads((SIFT / "prepared/splits.json").read_text(encoding="utf-8"))
        queries = np.load(SIFT / "prepared/queries.npy", mmap_mode="r")
        with httpx.Client(base_url=PROXY_URL, timeout=2, trust_env=False) as client:
            status = client.get("/status").raise_for_status().json()
    except (OSError, ValueError, httpx.HTTPError) as error:
        parser.exit(1, f"Could not prepare the search run. {error}\n")

    if not status["ready"]:
        parser.exit(1, f"Wait for the search nodes to come up at {PROXY_URL}/status.\n")
    if status["index_id"] != index["index_id"]:
        parser.exit(1, "The running proxy is using a different index. This script uses the local SIFT1M queries.\n")
    if splits["dataset_id"] != index["dataset_id"]:
        parser.exit(1, "The local query split and index belong to different SIFT1M builds.\n")

    query_ids = splits["evaluation_ids"][:REQUEST_COUNT]
    if len(query_ids) != REQUEST_COUNT:
        parser.exit(1, f"The SIFT1M evaluation split needs at least {REQUEST_COUNT} queries.\n")
    try:
        output.mkdir(parents=True)
    except OSError as error:
        parser.exit(1, f"Use a new folder for the client logs. {error}\n")

    print(f"Sending {REQUEST_COUNT} SIFT1M queries to {PROXY_URL} with {status['policy']} routing.", flush=True)
    started = perf_counter()
    with (output / "sent-requests.jsonl").open("x", encoding="utf-8", buffering=1) as log:
        successes, statuses, routes = asyncio.run(send_500_requests(queries, query_ids, log))

    summary = {
        "sent_searches": sum(statuses.values()),
        "successful_top_10_replies": successes,
        "http_status_counts": statuses,
        "replies_by_node": routes,
        "policy": status["policy"],
        "proxy_run_id": status["proxy_run_id"],
        "index_id": status["index_id"],
        "split_id": splits["split_id"],
        "concurrency": CONCURRENCY,
        "elapsed_s": round(perf_counter() - started, 3),
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"{successes}/{REQUEST_COUNT} searches returned ten neighbors. Results in {display_path(output)}/summary.json")
    return 0 if successes == REQUEST_COUNT else 1


if __name__ == "__main__":
    raise SystemExit(main())
