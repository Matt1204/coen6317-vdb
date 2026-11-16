"""Create a deterministic synthetic fixture, never a benchmark dataset.

Usage: python scripts/make_demo_index.py --output assets/demo
Refuses to overwrite an existing directory.
"""

import argparse
import hashlib
import json
from pathlib import Path

import faiss
import numpy as np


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
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = dict(schema_version=1, index_id="sha256:" + digest, index_sha256=digest,
                    index_type="ivf_flat", dimension=16, vector_count=512, nlist=8,
                    metric="l2", normalization="none", id_mapping="base_row_zero_based",
                    dataset_id="synthetic-demo-6317-not-a-benchmark")
    (output / "index-manifest.json").write_text(json.dumps(manifest, indent=2), "utf-8")
    (output / "query.json").write_text(json.dumps({"request_id": "demo-1", "vector": rows[0].tolist()}), "utf-8")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    print(make_demo(parser.parse_args().output))
