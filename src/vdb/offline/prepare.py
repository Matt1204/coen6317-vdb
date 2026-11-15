"""Validate SIFT1M and freeze a calibration/evaluation split before indexing."""

import gc
from pathlib import Path

import faiss
import numpy as np

from vdb.search_core.preprocessing import prepare_vectors
from .artifacts import checksum, identity, source_records, stage, write_json
from .datasets import open_source


def compare_neighbors(source, raw_query, supplied_ids, actual_ids):
    """Allow only distance-equivalent ties, preserving ID-based recall elsewhere."""
    supplied_ids, actual_ids = np.asarray(supplied_ids), np.asarray(actual_ids)
    if any(len(ids) != 10 or len(set(ids.tolist())) != 10 or (ids < 0).any()
           or (ids >= source.profile.base_count).any() for ids in (supplied_ids, actual_ids)):
        raise ValueError("Verification needs ten distinct in-range neighbors")
    query = prepare_vectors(np.asarray(raw_query).reshape(1, -1), source.profile.normalization)[0].astype(np.float64)
    def distances(ids):
        base = prepare_vectors(source.read_base(ids), source.profile.normalization).astype(np.float64)
        return np.sum((base - query) ** 2, axis=1) if source.profile.metric == "l2" else -(base @ query)
    supplied_scores, actual_scores = distances(supplied_ids), distances(actual_ids)
    tolerance = 1e-6 + 1e-5 * np.maximum(np.abs(supplied_scores[:-1]), np.abs(supplied_scores[1:]))
    ordered = bool(np.all(supplied_scores[:-1] <= supplied_scores[1:] + tolerance))
    same_ids = np.array_equal(supplied_ids, actual_ids)
    equivalent = bool(np.allclose(np.sort(supplied_scores), np.sort(actual_scores), rtol=1e-5, atol=1e-6))
    return {"supplied_ids": supplied_ids.tolist(), "actual_ids": actual_ids.tolist(),
            "supplied_scores": supplied_scores.tolist(), "actual_scores": actual_scores.tolist(),
            "passed": ordered and equivalent,
            "tie_note": "distance-equivalent neighbors" if not same_ids and ordered and equivalent else None}


def prepare(config):
    output = Path(config.paths.prepared)
    with stage(output, "prepare", config):
        source = open_source(config.dataset.profile, config.dataset.source_path)
        spec = source.profile
        before = source_records(source)
        for role in ("base", "training", "queries"):
            reader = source.readers[role]
            for start in range(0, reader.shape[0], config.build.block_rows):
                prepare_vectors(reader.read(slice(start, start + config.build.block_rows)), spec.normalization)
        truth = source.read_ground_truth(slice(None))
        if (truth < 0).any() or (truth >= spec.base_count).any():
            raise ValueError("Ground-truth IDs are out of range")
        truth = truth[:, :10].astype(np.int64)
        if truth.shape[1] != 10 or np.any(np.diff(np.sort(truth, axis=1), axis=1) == 0):
            raise ValueError("Ground truth must contain ten distinct neighbors per query")
        queries = source.read_queries(slice(None))
        count = int(np.floor(spec.query_count * config.split.calibration_fraction))
        if not 0 < count < spec.query_count or config.verification.sample_count > count:
            raise ValueError("Split is empty or verification sample exceeds calibration set")
        order = np.random.Generator(np.random.PCG64(config.split.seed)).permutation(spec.query_count)
        calibration, evaluation = np.sort(order[:count]).tolist(), np.sort(order[count:]).tolist()
        dataset_identity = {"profile": config.dataset.profile,
                            "source_role_checksums": {k: v["sha256"] for k, v in before.items()},
                            "metric": spec.metric, "normalization": spec.normalization,
                            "id_mapping": "base_row_zero_based"}
        dataset_id = identity(dataset_identity)
        split_identity = {"dataset_id": dataset_id, "calibration_ids": calibration, "evaluation_ids": evaluation}
        selected = np.random.Generator(np.random.PCG64(config.verification.seed)).choice(
            calibration, size=config.verification.sample_count, replace=False).tolist()
        exact = faiss.IndexFlatL2(spec.dimension) if spec.metric == "l2" else faiss.IndexFlatIP(spec.dimension)
        for start in range(0, spec.base_count, config.build.block_rows):
            exact.add(prepare_vectors(source.read_base(slice(start, start + config.build.block_rows)), spec.normalization))
        checks = []
        for query_id in selected:
            query = prepare_vectors(queries[query_id:query_id + 1], spec.normalization)
            _, ids = exact.search(query, 10)
            checks.append({"query_id": query_id, **compare_neighbors(source, queries[query_id], truth[query_id], ids[0])})
        del exact
        gc.collect()
        validation = {"schema_version": 1, "metric": spec.metric, "query_ids": selected,
                      "structural_checks": "all rows finite, dimensions/counts valid, ground truth valid",
                      "checks": checks, "passed": all(item["passed"] for item in checks)}
        write_json(output / "validation.json", validation)
        if not validation["passed"]:
            raise ValueError("Supplied ground truth disagrees with sampled exact search")
        if before != source_records(source):
            raise ValueError("Source files changed during preparation")
        np.save(output / "queries.npy", queries, allow_pickle=False)
        np.save(output / "ground-truth-top10.npy", truth, allow_pickle=False)
        write_json(output / "dataset.json", {
            "schema_version": 1, "dataset_id": dataset_id, "identity": dataset_identity,
            "profile": config.dataset.profile, "source_files": before,
            "dimension": spec.dimension, "base_count": spec.base_count,
            "training_count": spec.training_count, "query_count": spec.query_count,
            "metric": spec.metric, "normalization": spec.normalization, "id_mapping": "base_row_zero_based",
            "queries": {"path": "queries.npy", "sha256": checksum(output / "queries.npy")},
            "ground_truth": {"path": "ground-truth-top10.npy", "sha256": checksum(output / "ground-truth-top10.npy")},
        })
        write_json(output / "splits.json", {"schema_version": 1, **split_identity,
                   "split_id": identity(split_identity), "seed": config.split.seed,
                   "calibration_fraction": config.split.calibration_fraction})
    return output
