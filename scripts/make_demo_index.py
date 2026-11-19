"""Create a synthetic search demo and measure its adaptive search settings.

Usage: python scripts/make_demo_index.py --output assets/demo
Use --selection-only to add the selection to an existing demo index.
"""

import argparse
from pathlib import Path

import faiss
import numpy as np

from vdb.metrics import recall_at_10
from vdb.offline.artifacts import checksum, write_json
from vdb.search_core.index import load_index


DEMO_DATASET_ID = "synthetic-demo-6317-not-a-benchmark"


def make_selection(output):
    output = Path(output)
    index_path = output / "index.faiss"
    faiss.omp_set_num_threads(1)
    core = load_index(index_path, output / "index-manifest.json")
    manifest = core.manifest
    if manifest.dataset_id != DEMO_DATASET_ID:
        raise ValueError("Demo selection requires the synthetic demo index")

    base = faiss.read_index(str(index_path)).reconstruct_n(0, manifest.vector_count)
    queries = np.random.default_rng(6318).normal(size=(128, manifest.dimension)).astype("float32")
    # Compare each setting against an exact search over the saved demo vectors.
    exact = np.argsort(((queries[:, None] - base[None, :]) ** 2).sum(axis=-1), axis=1)[:, :10]
    prepared = [core.prepare_query(query) for query in queries]
    measurements = []
    for nprobe in range(1, manifest.nlist + 1):
        recalls = [recall_at_10(core.search(query, nprobe=nprobe).ids, neighbors.tolist())
                   for query, neighbors in zip(prepared, exact)]
        measurements.append({"nprobe": nprobe, "mean_recall_at_10": float(np.mean(recalls))})

    floor = 0.90
    candidates = [row["nprobe"] for row in measurements if row["mean_recall_at_10"] >= floor]
    selection = output / "selection"
    selection.mkdir(exist_ok=False)
    path = selection / "selection.json"
    write_json(path, {
        "schema_version": 1, "purpose": "synthetic_demo_smoke_only",
        "index_id": manifest.index_id, "dataset_id": manifest.dataset_id,
        "split_id": "synthetic-128-gaussian-seed-6318", "quality_floor": floor,
        "candidate_nprobes": candidates, "measurements": measurements,
    })
    write_json(selection / "stage.json", {
        "schema_version": 1, "stage": "select", "status": "complete",
        "output_checksums": {path.name: checksum(path)},
    })
    return selection


def make_demo(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    faiss.omp_set_num_threads(1)
    rows = np.random.default_rng(6317).normal(size=(512, 16)).astype("float32")
    index = faiss.IndexIVFFlat(faiss.IndexFlatL2(16), 16, 8, faiss.METRIC_L2)
    index.cp.seed = 6317
    index.train(rows)
    index.add(rows)
    path = output / "index.faiss"
    faiss.write_index(index, str(path))
    digest = checksum(path)
    manifest = dict(schema_version=1, index_id="sha256:" + digest, index_sha256=digest,
                    index_type="ivf_flat", dimension=16, vector_count=512, nlist=8,
                    metric="l2", normalization="none", id_mapping="base_row_zero_based",
                    dataset_id=DEMO_DATASET_ID)
    write_json(output / "index-manifest.json", manifest)
    write_json(output / "query.json", {"request_id": "demo-1", "vector": rows[0].tolist()})
    make_selection(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--selection-only", action="store_true",
                        help="Add a selection to an existing demo index")
    args = parser.parse_args()
    print(make_selection(args.output) if args.selection_only else make_demo(args.output))
