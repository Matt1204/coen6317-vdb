import json

import faiss
import numpy as np
import pytest

from vdb.search_core.index import InvalidSearchResult, load_index
from vdb.search_core.preprocessing import prepare_vectors
from vdb.metrics import nearest_rank, recall_at_10


@pytest.mark.parametrize("metric,normalization", [("l2", "none"), ("inner_product", "l2_unit")])
def test_full_probe_matches_exact_and_leaves_default(artifact_factory, metric, normalization):
    path, meta, rows = artifact_factory(metric, normalization)
    core = load_index(path, meta)
    exact = faiss.IndexFlatL2(8) if metric == "l2" else faiss.IndexFlatIP(8)
    exact.add(rows)
    old_probe = core._index.nprobe
    for raw in rows[:5]:
        query = core.prepare_query(raw)
        scores, ids = exact.search(query, 10)
        result = core.search(query, nprobe=8)
        assert result.ids == ids[0].tolist()
        np.testing.assert_allclose(result.distances, scores[0], atol=2e-6)
        core.search(query, nprobe=1)
        assert core._index.nprobe == old_probe


@pytest.mark.parametrize("value", [[], [1] * 7, [[1] * 8], [True] * 8, ["1"] * 8,
                                        [float("nan")] * 8, [float("inf")] * 8,
                                        [1e100] * 8, [10**400] * 8, None])
def test_bad_queries(core, value):
    with pytest.raises(ValueError):
        core.prepare_query(value)


def test_normalization_copies_and_handles_large_values():
    rows = np.array([[3, 4], [1e30, 1e30]], dtype="float32")
    original = rows.copy()
    normalized = prepare_vectors(rows, "l2_unit")
    np.testing.assert_array_equal(rows, original)
    np.testing.assert_allclose(np.linalg.norm(normalized, axis=1), 1, rtol=1e-6)
    with pytest.raises(ValueError):
        prepare_vectors([[0, 0]], "l2_unit")


@pytest.mark.parametrize("field,value", [("dimension", 9), ("metric", "inner_product"),
                                         ("nlist", 4), ("vector_count", 511), ("schema_version", 2)])
def test_metadata_mismatch(artifact_factory, field, value):
    path, meta, _ = artifact_factory()
    data = json.loads(meta.read_text())
    data[field] = value
    meta.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_index(path, meta)


def test_checksum_and_row_ids(artifact_factory):
    path, meta, _ = artifact_factory()
    with path.open("ab") as stream:
        stream.write(b"corrupted")
    with pytest.raises(ValueError, match="checksum"):
        load_index(path, meta)
    path, meta, _ = artifact_factory(bad_ids=True)
    with pytest.raises(ValueError, match="row IDs"):
        load_index(path, meta)


def test_partial_results_and_invalid_outputs(core):
    class Stub:
        def search(self, *args, **kwargs):
            return self.scores, self.ids
    stub = Stub()
    core._index = stub
    query = core.prepare_query([1] * 8)
    stub.scores = np.array([[0.5, np.inf]])
    stub.ids = np.array([[3, -1]])
    assert core.search(query, nprobe=1).ids == [3]
    for ids, scores in [([3, 3], [1, 2]), ([512, -1], [1, 2]), ([3, -1], [np.nan, 2])]:
        stub.ids, stub.scores = np.array([ids]), np.array([scores])
        with pytest.raises(InvalidSearchResult):
            core.search(query, nprobe=1)


def test_metric_semantics():
    assert nearest_rank([]) is None
    assert nearest_rank(range(1, 21)) == 19
    assert recall_at_10([0, 0, 1], range(10)) == 0.2
