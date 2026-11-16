"""Validated immutable CPU IVF-Flat artifacts and per-call search parameters."""

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Literal

import faiss
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .preprocessing import prepare_vectors


class IndexManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    schema_version: Literal[1]
    index_id: str = Field(min_length=1)
    index_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    index_type: Literal["ivf_flat"]
    dimension: int = Field(gt=0)
    vector_count: int = Field(ge=10)
    nlist: int = Field(gt=0)
    metric: Literal["l2", "inner_product"]
    normalization: Literal["none", "l2_unit"]
    id_mapping: Literal["base_row_zero_based"]
    dataset_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_identity(self):
        if self.index_id != "sha256:" + self.index_sha256:
            raise ValueError("index_id must identify the serialized index checksum")
        return self


@dataclass(frozen=True)
class CoreResult:
    ids: list[int]
    distances: list[float]

    @property
    def result_count(self):
        return len(self.ids)


class InvalidSearchResult(RuntimeError):
    pass


class SearchCore:
    def __init__(self, index, manifest: IndexManifest):
        self._index = index
        self.manifest = manifest

    def prepare_query(self, values) -> np.ndarray:
        if isinstance(values, np.ndarray):
            if values.ndim != 1:
                raise ValueError("Expected one query vector")
            matrix = values.reshape(1, -1)
        else:
            matrix = [values]
        result = prepare_vectors(matrix, self.manifest.normalization)
        if result.shape != (1, self.manifest.dimension):
            raise ValueError("Query dimension does not match index")
        return result

    def search(self, prepared_query, *, k: int = 10, nprobe: int) -> CoreResult:
        if type(k) is not int or not 1 <= k <= self.manifest.vector_count:
            raise ValueError("Invalid k")
        if type(nprobe) is not int or not 1 <= nprobe <= self.manifest.nlist:
            raise ValueError("Invalid nprobe")
        if (not isinstance(prepared_query, np.ndarray)
                or prepared_query.shape != (1, self.manifest.dimension)
                or prepared_query.dtype != np.float32
                or not prepared_query.flags.c_contiguous
                or not np.isfinite(prepared_query).all()):
            raise ValueError("Search requires a prepared contiguous float32 query")
        scores, ids = self._index.search(
            prepared_query, k, params=faiss.SearchParametersIVF(nprobe=nprobe)
        )
        valid = ids[0] != -1
        neighbors, distances = ids[0][valid], scores[0][valid]
        if ((neighbors < 0).any() or (neighbors >= self.manifest.vector_count).any()
                or len(np.unique(neighbors)) != len(neighbors)
                or not np.isfinite(distances).all()):
            raise InvalidSearchResult("Invalid neighbor IDs or scores")
        return CoreResult(neighbors.tolist(), distances.tolist())


def load_index(path, manifest_path) -> SearchCore:
    manifest = IndexManifest.model_validate_json(Path(manifest_path).read_text("utf-8"))
    with Path(path).open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    if checksum != manifest.index_sha256:
        raise ValueError("Index checksum mismatch")
    index = faiss.read_index(str(path))
    expected_metric = faiss.METRIC_L2 if manifest.metric == "l2" else faiss.METRIC_INNER_PRODUCT
    if type(index) is not faiss.IndexIVFFlat:
        raise ValueError("Only an unwrapped CPU IndexIVFFlat is supported")
    quantizer = faiss.downcast_index(index.quantizer)
    if not isinstance(quantizer, faiss.IndexFlat) or quantizer.metric_type != expected_metric:
        raise ValueError("Expected a matching flat coarse quantizer")
    if (not index.is_trained or index.d != manifest.dimension
            or index.ntotal != manifest.vector_count or index.nlist != manifest.nlist
            or index.metric_type != expected_metric or quantizer.ntotal != manifest.nlist):
        raise ValueError("Index metadata does not match manifest")
    # Verify the row-ID promise once at load time, including duplicates/gaps.
    seen = np.zeros(manifest.vector_count, dtype=bool)
    count = 0
    for cluster in range(index.nlist):
        size = index.invlists.list_size(cluster)
        if not size:
            continue
        pointer = index.invlists.get_ids(cluster)
        try:
            ids = faiss.rev_swig_ptr(pointer, size)
            if ((ids < 0).any() or (ids >= manifest.vector_count).any()
                    or len(np.unique(ids)) != size or seen[ids].any()):
                raise ValueError("Index IDs must be exactly zero-based base row IDs")
            seen[ids] = True
            count += size
        finally:
            index.invlists.release_ids(cluster, pointer)
    if count != manifest.vector_count or not seen.all():
        raise ValueError("Index has missing row IDs")
    core = SearchCore(index, manifest)
    # Exercise the required API before readiness, without mutating index.nprobe.
    default_probe = index.nprobe
    core.search(np.zeros((1, manifest.dimension), dtype=np.float32), k=10, nprobe=1)
    if index.nprobe != default_probe:
        raise ValueError("Per-call search changed shared index parameters")
    return core
