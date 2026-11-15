"""Read-only TEXMEX readers. No downloads or implicit dataset substitutions."""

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


PROFILES = {"sift1m": DatasetProfile(128, 1_000_000, 100_000, 10_000)}


class DatasetSource:
    def __init__(self, profile, path):
        if profile not in PROFILES:
            raise ValueError("This increment implements sift1m only")
        self.profile_name = profile
        self.profile = spec = PROFILES[profile]
        self.path = Path(path).resolve()
        self.readers = {
            "base": VecsReader(self.path / "sift_base.fvecs", dimension=spec.dimension, count=spec.base_count),
            "training": VecsReader(self.path / "sift_learn.fvecs", dimension=spec.dimension, count=spec.training_count),
            "queries": VecsReader(self.path / "sift_query.fvecs", dimension=spec.dimension, count=spec.query_count),
            "ground_truth": VecsReader(self.path / "sift_groundtruth.ivecs", dimension=spec.truth_width,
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
