import json

import faiss
import numpy as np
import pytest

from vdb.offline.artifacts import checksum, load_prepared, read_json, write_json
from vdb.offline.build import build
from vdb.offline.config import OfflineConfig
from vdb.offline.datasets import DatasetProfile, PROFILES, VecsReader
from vdb.offline.prepare import prepare
from vdb.search_core.index import load_index


def write_vecs(path, values, integer=False):
    values = np.asarray(values, dtype="<i4" if integer else "<f4")
    rows = np.empty((len(values), values.shape[1] + 1), dtype="<i4")
    rows[:, 0] = values.shape[1]
    rows[:, 1:] = values if integer else values.view("<i4")
    rows.tofile(path)


@pytest.fixture
def offline_config(tmp_path, monkeypatch):
    # A fixture-only replacement profile; production counts cannot be overridden
    # via YAML, and these fixtures generate their own ground truth.
    monkeypatch.setitem(PROFILES, "sift1m", DatasetProfile(8, 256, 256, 20, 10))
    directory = tmp_path / "raw"
    directory.mkdir()
    rng = np.random.default_rng(6317)
    base = rng.normal(size=(256, 8)).astype("float32")
    train = rng.normal(size=(256, 8)).astype("float32")
    queries = rng.normal(size=(20, 8)).astype("float32")
    faiss.omp_set_num_threads(1)
    exact = faiss.IndexFlatL2(8)
    exact.add(base)
    _, truth = exact.search(queries, 10)
    for name, values, integer in [("base.fvecs", base, False), ("learn.fvecs", train, False),
                                  ("query.fvecs", queries, False), ("groundtruth.ivecs", truth, True)]:
        write_vecs(directory / ("sift_" + name), values, integer)
    return OfflineConfig(dataset={"profile": "sift1m", "source_path": str(directory)},
                         paths={"prepared": str(tmp_path / "prepared"), "index": str(tmp_path / "index")},
                         threads={"faiss": 1, "blas": 1}, verification={"sample_count": 4},
                         build={"nlist": 4, "training_count": 200, "iterations": 4, "block_rows": 37})


def test_complete_prepare_build_and_shared_core(offline_config):
    config = offline_config
    prepare(config)
    prepared = load_prepared(config.paths.prepared)
    assert len(prepared["splits"]["calibration_ids"]) == 4
    assert len(prepared["splits"]["evaluation_ids"]) == 16
    output = build(config)
    assert read_json(output / "stage.json")["status"] == "complete"
    assert read_json(output / "checks.json")["passed"]
    core = load_index(output / "index.faiss", output / "index-manifest.json")
    for q in prepared["splits"]["calibration_ids"]:
        assert core.search(core.prepare_query(prepared["queries"][q]), nprobe=4).ids == prepared["truth"][q].tolist()
    training = np.load(output / "training-ids.npy", allow_pickle=False)
    assert len(set(training.tolist())) == 200 and training.max() < 256
    with pytest.raises(FileExistsError):
        prepare(config)
    with pytest.raises(FileExistsError):
        build(config)


def test_split_reproducible_and_sources_unchanged(offline_config, tmp_path):
    config = offline_config
    from pathlib import Path
    source = Path(config.dataset.source_path)
    original = {p.name: checksum(p) for p in source.iterdir()}
    first = prepare(config)
    config.paths.prepared = str(tmp_path / "prepared-second")
    second = prepare(config)
    assert read_json(first / "splits.json") == read_json(second / "splits.json")
    assert original == {p.name: checksum(p) for p in source.iterdir()}


@pytest.mark.parametrize("kind", ["prefix", "truncated", "nonfinite", "bad_truth", "duplicate_truth"])
def test_malformed_sources_fail_stage(offline_config, kind):
    from pathlib import Path
    config = offline_config
    path = Path(config.dataset.source_path) / ("sift_groundtruth.ivecs" if "truth" in kind else "sift_base.fvecs")
    if kind == "truncated":
        path.write_bytes(path.read_bytes()[:-4])
    else:
        data = np.fromfile(path, dtype="<i4").copy()
        if kind == "prefix":
            data[9] = 7
        elif kind == "nonfinite":
            data[1] = np.array([np.nan], dtype="<f4").view("<i4")[0]
        elif kind == "bad_truth":
            data[1] = 256
        else:
            data[2] = data[1]
        data.tofile(path)
    with pytest.raises(ValueError):
        prepare(config)
    assert read_json(Path(config.paths.prepared) / "stage.json")["status"] == "failed"


def test_checksum_and_incomplete_stage_rejected(offline_config):
    from pathlib import Path
    config = offline_config
    output = prepare(config)
    meta = read_json(output / "stage.json")
    meta["status"] = "running"
    write_json(output / "stage.json", meta)
    with pytest.raises(ValueError, match="complete"):
        load_prepared(output)
    meta["status"] = "complete"
    write_json(output / "stage.json", meta)
    with (output / "queries.npy").open("ab") as stream:
        stream.write(b"change")
    with pytest.raises(ValueError, match="changed artifact"):
        build(config)
    assert not Path(config.paths.index).exists()


def test_changed_raw_source_rejected_before_build(offline_config):
    from pathlib import Path
    config = offline_config
    prepare(config)
    path = Path(config.dataset.source_path) / "sift_learn.fvecs"
    data = np.fromfile(path, dtype="<i4").copy()
    data[1] = 0
    data.tofile(path)
    with pytest.raises(ValueError, match="Source files"):
        build(config)
    assert read_json(Path(config.paths.index) / "stage.json")["status"] == "failed"
    assert not (Path(config.paths.index) / "index-manifest.json").exists()


def test_read_requested_order_and_duplicates(tmp_path):
    values = np.arange(12, dtype="float32").reshape(4, 3)
    path = tmp_path / "vectors.fvecs"
    write_vecs(path, values)
    reader = VecsReader(path, dimension=3, count=4)
    np.testing.assert_array_equal(reader.read([3, 0, 3]), values[[3, 0, 3]])


def test_wrong_ground_truth_detected_by_exact_search(offline_config):
    from pathlib import Path
    config = offline_config
    path = Path(config.dataset.source_path) / "sift_groundtruth.ivecs"
    data = np.fromfile(path, dtype="<i4").reshape(20, 11).copy()
    data[:, 1:] = np.arange(10)
    data.tofile(path)
    with pytest.raises(ValueError, match="disagrees"):
        prepare(config)


def test_reject_insufficient_training_and_unimplemented_profiles(offline_config):
    data = offline_config.model_dump()
    data["build"]["training_count"] = 10
    with pytest.raises(ValueError, match="39"):
        OfflineConfig.model_validate(data)
    data = offline_config.model_dump()
    data["dataset"]["profile"] = "deep1m"
    with pytest.raises(ValueError):
        OfflineConfig.model_validate(data)
