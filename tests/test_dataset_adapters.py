import faiss
import h5py
import numpy as np

from test_offline import write_vecs
from vdb.offline.artifacts import load_prepared, read_json
from vdb.offline.build import build
from vdb.offline.config import OfflineConfig
from vdb.offline.datasets import DatasetProfile, PROFILES, open_source
from vdb.offline.prepare import prepare
from vdb.search_core.preprocessing import prepare_vectors


def test_glove_reader_preserves_order_and_shared_normalization(tmp_path, monkeypatch):
    monkeypatch.setitem(PROFILES, "glove100", DatasetProfile(8, 256, 256, 20, 10, "inner_product", "l2_unit"))
    rng = np.random.default_rng(5)
    base = rng.normal(size=(256, 8)).astype("float32")
    queries = rng.normal(size=(20, 8)).astype("float32")
    faiss.omp_set_num_threads(1)
    exact = faiss.IndexFlatIP(8)
    exact.add(prepare_vectors(base, "l2_unit"))
    _, truth = exact.search(prepare_vectors(queries, "l2_unit"), 10)
    path = tmp_path / "glove.h5"
    with h5py.File(path, "w") as handle:
        handle.attrs["distance"] = "angular"
        handle["train"], handle["test"], handle["neighbors"] = base, queries, truth.astype("int32")
    source = open_source("glove100", path)
    np.testing.assert_array_equal(source.read_training([7, 0, 7, 4]), base[[7, 0, 7, 4]])
    config = OfflineConfig(dataset={"profile": "glove100", "source_path": str(path)},
                           paths={"prepared": str(tmp_path / "prepared"), "index": str(tmp_path / "index")},
                           threads={"faiss": 1, "blas": 1}, verification={"sample_count": 4},
                           build={"nlist": 4, "training_count": 200, "iterations": 4})
    prepare(config)
    loaded = load_prepared(config.paths.prepared)
    np.testing.assert_array_equal(loaded["queries"], queries)  # exports stay raw
    output = build(config)
    assert read_json(output / "checks.json")["training_source_role"] == "base"
    assert read_json(output / "checks.json")["passed"]
    np.testing.assert_array_equal(source.read_base(slice(None)), base)


def test_deep_uses_its_profile_and_filenames(tmp_path, monkeypatch):
    monkeypatch.setitem(PROFILES, "deep1m", DatasetProfile(3, 12, 12, 2, 10))
    for suffix, values, integer in [
        ("base.fvecs", np.ones((12, 3)), False), ("learn.fvecs", np.ones((12, 3)), False),
        ("query.fvecs", np.ones((2, 3)), False), ("groundtruth.ivecs", np.tile(np.arange(10), (2, 1)), True)]:
        write_vecs(tmp_path / ("deep1M_" + suffix), values, integer)
    source = open_source("deep1m", tmp_path)
    assert source.read_queries([1, 0]).shape == (2, 3)
    assert source.profile.metric == "l2"
