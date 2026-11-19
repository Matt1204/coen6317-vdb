"""Check any supported dataset node against its core using calibration queries.

Starts one temporary local HTTP node, drains it, and saves a JSON check report.
This is an integration check, not a load test, calibration sweep, or SLO claim.
"""

import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import time


async def serve(config_path):
    from vdb.service.config import load_config
    from vdb.service.main import create_server
    server, runtime = create_server(load_config(config_path))
    async def stop_on_input():
        await asyncio.to_thread(sys.stdin.readline)
        runtime.stop_accepting()
        server.should_exit = True
    stopper = asyncio.create_task(stop_on_input())
    await server.serve()
    await stopper
    if runtime.failure_reason:
        raise SystemExit(1)


def check(args):
    from vdb.service.config import load_config
    from vdb.service.telemetry import find_service_run
    config = load_config(args.config)
    # The child sets numerical thread limits via create_server; the parent only
    # computes correctness references and makes no timing comparisons.
    import faiss
    import httpx
    import numpy as np
    from vdb.metrics import recall_at_10
    from vdb.offline.artifacts import load_prepared, read_json
    from vdb.search_core.index import load_index
    faiss.omp_set_num_threads(config.faiss_threads)
    prepared = load_prepared(args.prepared)
    core = load_index(config.index.path, config.index.manifest_path)
    if core.manifest.dataset_id != prepared["dataset"]["dataset_id"]:
        raise ValueError("Prepared data and index identities differ")
    report_path = Path(args.output)
    if report_path.exists():
        raise FileExistsError(report_path)
    url = f"http://127.0.0.1:{config.http.port}"
    # Refuse to attach accidentally to another process already using the port.
    import socket
    with socket.socket() as probe:
        probe.bind((config.http.host, config.http.port))
    process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve", str(Path(args.config).resolve())],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    checks, health = [], None
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            deadline = time.monotonic() + 90
            while True:
                if process.poll() is not None:
                    raise RuntimeError(process.stdout.read())
                try:
                    response = client.get(url + "/health")
                    if response.status_code == 200:
                        health = response.json()
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError("Node startup timed out")
                time.sleep(0.1)
            if health["index_id"] != core.manifest.index_id or health["node_id"] != config.node_id:
                raise ValueError("HTTP node identity mismatch")
            # Reuse exact-verification calibration IDs, never held-out evaluation.
            for query_id in prepared["validation"]["query_ids"]:
                raw = prepared["queries"][query_id]
                response = client.post(url + "/search", json={"request_id": f"core-check-{query_id}", "vector": raw.tolist()})
                response.raise_for_status()
                result = response.json()
                allowed = config.controller.candidate_nprobes if config.controller else [config.initial_nprobe]
                expected = core.search(core.prepare_query(raw), nprobe=result["nprobe"])
                if (result["ids"] != expected.ids or not np.allclose(result["distances"], expected.distances, rtol=1e-6, atol=1e-6)
                        or result["nprobe"] not in allowed or result["service_run_id"] != health["service_run_id"]):
                    raise ValueError("HTTP search differs from shared offline core")
                checks.append({"query_id": query_id, "http_core_match": True,
                               "nprobe": result["nprobe"],
                               "result_count": len(result["ids"]),
                               "recall_at_10": recall_at_10(result["ids"], prepared["truth"][query_id])})
            status = client.get(url + "/status").json()
            assert status["counters"]["completed"] == len(checks)
    finally:
        try:
            output, _ = process.communicate(input="stop\n", timeout=config.shutdown_grace_s * 2 + 10)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
            raise RuntimeError("Node did not drain: " + output)
        if process.returncode != 0:
            raise RuntimeError("Node exited unsuccessfully: " + output)
    directory = find_service_run(config.output_root, health["service_run_id"])
    manifest = read_json(directory / "manifest.json")
    records = [json.loads(line) for line in (directory / "requests.jsonl").read_text().splitlines()]
    if manifest["status"] != "complete" or len(records) != len(checks) or any(r["state"] != "completed" for r in records):
        raise ValueError("Persisted run records are incomplete")
    report = {"schema_version": 1, "purpose": "development_integration_check_not_calibration",
              "index_id": core.manifest.index_id, "dataset_id": core.manifest.dataset_id,
              "split_id": prepared["splits"]["split_id"], "nprobe": config.initial_nprobe,
              "query_count": len(checks), "checks": checks,
              "mean_recall_at_10_on_verification_subset": sum(x["recall_at_10"] for x in checks) / len(checks),
              "service_run_id": health["service_run_id"], "persisted_records": len(records),
              "shutdown_status": manifest["status"], "passed": True}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
    print(json.dumps({k: v for k, v in report.items() if k != "checks"}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", help=argparse.SUPPRESS)
    parser.add_argument("--config")
    parser.add_argument("--prepared")
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.serve:
        asyncio.run(serve(args.serve))
    elif all((args.config, args.prepared, args.output)):
        check(args)
    else:
        parser.error("--config, --prepared and --output are required")
