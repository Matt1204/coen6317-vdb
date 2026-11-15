import hashlib
import json

import faiss
import numpy as np
import pytest

from vdb.search_core.index import load_index
from vdb.search_core.preprocessing import prepare_vectors
from vdb.service.config import ServiceConfig


@pytest.fixture
def artifact_factory(tmp_path):
    def build(metric="l2", normalization="none", bad_ids=False):
        directory = tmp_path / f"{metric}-{normalization}-{bad_ids}"
        directory.mkdir()
        faiss.omp_set_num_threads(1)
        base = prepare_vectors(np.random.default_rng(17).normal(size=(512, 8)), normalization)
        code = faiss.METRIC_L2 if metric == "l2" else faiss.METRIC_INNER_PRODUCT
        quantizer = faiss.IndexFlatL2(8) if metric == "l2" else faiss.IndexFlatIP(8)
        index = faiss.IndexIVFFlat(quantizer, 8, 8, code)
        index.cp.seed = 6317
        index.train(base)
        if bad_ids:
            index.add_with_ids(base, np.arange(512, dtype="int64") + 1)
        else:
            index.add(base)
        path = directory / "index.faiss"
        faiss.write_index(index, str(path))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest = dict(schema_version=1, index_id="sha256:" + digest, index_sha256=digest,
                        index_type="ivf_flat", dimension=8, vector_count=512, nlist=8,
                        metric=metric, normalization=normalization,
                        id_mapping="base_row_zero_based", dataset_id="synthetic-test")
        meta = directory / "index-manifest.json"
        meta.write_text(json.dumps(manifest), "utf-8")
        return path, meta, base
    return build


@pytest.fixture
def core(artifact_factory):
    path, meta, _ = artifact_factory()
    return load_index(path, meta)


@pytest.fixture
def config(tmp_path):
    return ServiceConfig(node_id="test-node", index={"path": "unused", "manifest_path": "unused"},
                         mode="fixed", initial_nprobe=8, queue_capacity=2,
                         faiss_threads=1, blas_threads=1, output_root=str(tmp_path / "runs"),
                         telemetry={"buffer_records": 1000, "batch_records": 16, "flush_interval_s": 0.01})
