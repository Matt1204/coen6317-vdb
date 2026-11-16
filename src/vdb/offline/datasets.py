"""Read-only TEXMEX/HDF5 readers with explicit benchmark profiles."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np


class VecsReader:
    def __init__(self, path, *, dimension, count, integer=False):
        self.path = Path(path).resolve()
        expected_size = count * (dimension + 1) * 4
        if self.path.stat().st_size != expected_size:
            raise ValueError(f"Unexpected file size/count for {self.path.name}")
        raw = np.memmap(self.path, dtype="<i4", mode="r", shape=(count, dimension + 1))
        if not np.all(raw[:, 0] == dimension):
            raise ValueError(f"Invalid dimension prefix in {self.path.name}")
        self._raw = raw
        self.values = raw[:, 1:] if integer else raw[:, 1:].view("<f4")
        self.shape = (count, dimension)

    def read(self, ids_or_slice):
        return np.array(self.values[ids_or_slice], copy=True, order="C")


@dataclass(frozen=True)
class DatasetProfile:
    dimension: int
    base_count: int
    training_count: int
    query_count: int
    truth_width: int = 100
    metric: str = "l2"
    normalization: str = "none"


PROFILES = {
    "sift1m": DatasetProfile(128, 1_000_000, 100_000, 10_000),
    "deep1m": DatasetProfile(256, 1_000_000, 300_000, 1_000),
    "glove100": DatasetProfile(100, 1_183_514, 1_183_514, 10_000, metric="inner_product", normalization="l2_unit"),
}


class Hdf5Reader:
    def __init__(self, path, key, shape, *, integer=False):
        import h5py
        self.path, self.key, self.shape = Path(path).resolve(), key, shape
        with h5py.File(self.path, "r") as source:
            values = source[key]
            if values.shape != shape or values.dtype.kind not in ("iu" if integer else "f") or values.dtype.itemsize != 4:
                raise ValueError(f"Unexpected HDF5 shape/dtype for {key}")

    def read(self, ids_or_slice):
        import h5py
        with h5py.File(self.path, "r") as source:
            values = source[self.key]
            if isinstance(ids_or_slice, slice):
                return np.array(values[ids_or_slice], copy=True, order="C")
            ids = np.asarray(ids_or_slice)
            if ids.ndim != 1 or ids.dtype.kind not in "iu" or (ids < 0).any() or (ids >= self.shape[0]).any():
                raise ValueError("Invalid HDF5 row IDs")
            # Read blocks instead of expensive huge HDF5 fancy-index lists.
            # Preserve arbitrary order and duplicates in the caller's request.
            unique, inverse = np.unique(ids, return_inverse=True)
            selected = np.empty((len(unique), self.shape[1]), dtype=values.dtype)
            groups = unique // 16384
            for group in np.unique(groups):
                positions = np.flatnonzero(groups == group)
                start = int(group) * 16384
                block = values[start:start + 16384]
                selected[positions] = block[unique[positions] - start]
            return np.ascontiguousarray(selected[inverse])


class DatasetSource:
    def __init__(self, profile, path):
        if profile not in PROFILES:
            raise ValueError("Unsupported dataset profile")
        self.profile_name = profile
        self.profile = spec = PROFILES[profile]
        self.path = Path(path).resolve()
        if profile == "glove100":
            import h5py
            with h5py.File(self.path, "r") as source:
                distance = source.attrs.get("distance")
                if isinstance(distance, bytes):
                    distance = distance.decode()
                if distance != "angular":
                    raise ValueError("Expected GloVe angular metadata")
            self.readers = {
                "base": Hdf5Reader(self.path, "train", (spec.base_count, spec.dimension)),
                "training": Hdf5Reader(self.path, "train", (spec.training_count, spec.dimension)),
                "queries": Hdf5Reader(self.path, "test", (spec.query_count, spec.dimension)),
                "ground_truth": Hdf5Reader(self.path, "neighbors", (spec.query_count, spec.truth_width), integer=True),
            }
            return
        prefix = "sift" if profile == "sift1m" else "deep1M"
        self.readers = {
            "base": VecsReader(self.path / f"{prefix}_base.fvecs", dimension=spec.dimension, count=spec.base_count),
            "training": VecsReader(self.path / f"{prefix}_learn.fvecs", dimension=spec.dimension, count=spec.training_count),
            "queries": VecsReader(self.path / f"{prefix}_query.fvecs", dimension=spec.dimension, count=spec.query_count),
            "ground_truth": VecsReader(self.path / f"{prefix}_groundtruth.ivecs", dimension=spec.truth_width,
                                       count=spec.query_count, integer=True),
        }

    def read_base(self, ids_or_slice):
        return self.readers["base"].read(ids_or_slice)

    def read_training(self, ids):
        return self.readers["training"].read(ids)

    def read_queries(self, ids):
        return self.readers["queries"].read(ids)

    def read_ground_truth(self, ids):
        return self.readers["ground_truth"].read(ids)


def open_source(profile, path):
    return DatasetSource(profile, path)
