"""Single persistent search thread, frozen query split and auditable raw results."""

from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
import time

import faiss
import numpy as np

from vdb.metrics import nearest_rank, recall_at_10
from vdb.search_core.index import load_index
from .artifacts import checksum, load_prepared, read_json, stage, verify_stage, write_json


def summarize(records, query_ids, probes, rounds):
    """Regenerate summaries, rejecting duplicates, missing rows and changed IDs."""
    expected = {(r, p, q) for r in range(rounds) for p in probes for q in query_ids}
    rows = {}
    first_ids = {}
    for row in records:
        key = (row["round"], row["nprobe"], row["query_id"])
        if key not in expected or key in rows:
            raise ValueError("Duplicate or unexpected calibration record")
        if type(row["search_ns"]) is not int or row["search_ns"] < 0 or not 0 <= row["recall_at_10"] <= 1:
            raise ValueError("Invalid measurement")
        if row["result_count"] != len(row["ids"]) or len(set(row["ids"])) != len(row["ids"]) or len(row["ids"]) > 10:
            raise ValueError("Invalid calibration result IDs")
        identity = (row["nprobe"], row["query_id"])
        if identity in first_ids and first_ids[identity] != row["ids"]:
            raise ValueError("Search results changed between rounds")
        first_ids[identity] = row["ids"]
        rows[key] = row
    if rows.keys() != expected:
        raise ValueError("Incomplete calibration record coverage")
    summaries, round_summaries = [], []
    for probe in probes:
        latencies = [rows[(r, probe, q)]["search_ns"] / 1e6 for r in range(rounds) for q in query_ids]
        summaries.append(dict(nprobe=probe, query_count=len(query_ids), round_count=rounds,
                              timing_sample_count=len(latencies),
                              mean_recall_at_10=sum(rows[(0, probe, q)]["recall_at_10"] for q in query_ids) / len(query_ids),
                              median_search_ms=nearest_rank(latencies, .5), p95_search_ms=nearest_rank(latencies)))
        for r in range(rounds):
            values = [rows[(r, probe, q)]["search_ns"] / 1e6 for q in query_ids]
            round_summaries.append(dict(round=r, nprobe=probe, query_count=len(query_ids),
                                        median_search_ms=nearest_rank(values, .5), p95_search_ms=nearest_rank(values)))
    return summaries, round_summaries


def write_csv(path, rows):
    with Path(path).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def calibrate(config):
    if config.calibration is None or config.paths.calibration is None:
        raise ValueError("calibration settings and paths.calibration are required")
    settings = config.calibration
    prepared = load_prepared(config.paths.prepared)
    index_path = Path(config.paths.index)
    index_stage = verify_stage(index_path, "build")
    core = load_index(index_path / "index.faiss", index_path / "index-manifest.json")
    if core.manifest.dataset_id != prepared["dataset"]["dataset_id"]:
        raise ValueError("Index and prepared dataset differ")
    if prepared["dataset"]["profile"] != config.dataset.profile:
        raise ValueError("Configured profile differs from prepared data")
    probes = settings.nprobes
    if probes is None:
        probes, p = [], 1
        while p < core.manifest.nlist:
            probes.append(p)
            p *= 2
        probes.append(core.manifest.nlist)
    if probes[-1] > core.manifest.nlist:
        raise ValueError("Calibration nprobe exceeds nlist")
    query_ids = prepared["splits"]["calibration_ids"]
    queries = {q: core.prepare_query(prepared["queries"][q]) for q in query_ids}
    output = Path(config.paths.calibration)
    upstream = {"prepared_stage_id": prepared["stage"]["stage_id"], "index_stage_id": index_stage["stage_id"],
                "index_id": core.manifest.index_id, "split_id": prepared["splits"]["split_id"],
                "prepared_stage_sha256": checksum(Path(config.paths.prepared) / "stage.json"),
                "index_stage_sha256": checksum(index_path / "stage.json")}
    with stage(output, "calibrate", config, upstream) as metadata:
        rng = np.random.Generator(np.random.PCG64(settings.seed))
        orders = [{"round": r, "nprobes": rng.permutation(probes).tolist(),
                   "query_ids": rng.permutation(query_ids).tolist()} for r in range(settings.rounds)]
        write_json(output / "orders.json", {"schema_version": 1, "orders": orders,
                   "warmup_queries": settings.warmup_queries})
        write_json(output / "calibration.json", {"schema_version": 1, "dataset_id": core.manifest.dataset_id,
                   "index_id": core.manifest.index_id, "split_id": prepared["splits"]["split_id"],
                   "query_ids": query_ids, "nprobes": probes, "rounds": settings.rounds,
                   "purpose": settings.purpose, "machine_id": settings.machine_id})
        def initialize():
            faiss.omp_set_num_threads(config.threads.faiss)
        def block(probe, order):
            for i in range(settings.warmup_queries):
                core.search(queries[order[i % len(order)]], nprobe=probe)
            results = []
            for q in order:
                start = time.perf_counter_ns()
                result = core.search(queries[q], nprobe=probe)
                elapsed = time.perf_counter_ns() - start
                results.append((q, result, elapsed))
            return results
        position = 0
        with ThreadPoolExecutor(max_workers=1, initializer=initialize) as executor, (output / "measurements.jsonl").open("w", encoding="utf-8") as stream:
            for order in orders:
                for probe in order["nprobes"]:
                    results = executor.submit(block, probe, order["query_ids"]).result()
                    for q, result, elapsed in results:
                        record = dict(schema_version=1, stage_id=metadata["stage_id"], index_id=core.manifest.index_id,
                                      split_id=prepared["splits"]["split_id"], round=order["round"], position=position,
                                      query_id=q, nprobe=probe, ids=result.ids, result_count=result.result_count,
                                      recall_at_10=recall_at_10(result.ids, prepared["truth"][q]), search_ns=elapsed)
                        stream.write(json.dumps(record, allow_nan=False) + "\n")
                        position += 1
                    stream.flush()
                    print(f"round {order['round'] + 1}/{settings.rounds}, nprobe={probe}: {len(results)} measured searches", flush=True)
        # Read back the persisted measurements; never trust only an in-memory count.
        with (output / "measurements.jsonl").open(encoding="utf-8") as stream:
            summaries, rounds = summarize((json.loads(line) for line in stream), query_ids, probes, settings.rounds)
        write_csv(output / "summary.csv", summaries)
        write_csv(output / "round-summary.csv", rounds)
    return output
