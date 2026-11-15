"""Configuration for the first two offline stages: prepare and build."""

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
import yaml

from vdb.service.config import StrictModel


class DatasetConfig(StrictModel):
    profile: Literal["sift1m"]
    source_path: str


class PathsConfig(StrictModel):
    prepared: str
    index: str


class SplitConfig(StrictModel):
    calibration_fraction: float = Field(default=0.2, gt=0, lt=1)
    seed: int = Field(default=20261025, ge=0)


class VerificationConfig(StrictModel):
    sample_count: int = Field(default=32, gt=0)
    seed: int = Field(default=20261027, ge=0)


class BuildConfig(StrictModel):
    nlist: int = Field(default=1024, gt=0)
    training_count: int = Field(default=65536, gt=0)
    seed: int = Field(default=20261026, ge=0, le=2147483647)
    iterations: int = Field(default=20, gt=0)
    block_rows: int = Field(default=16384, gt=0)

    @model_validator(mode="after")
    def sufficient_training(self):
        if self.training_count < 39 * self.nlist:
            raise ValueError("training_count must be at least 39 * nlist")
        return self


class ThreadConfig(StrictModel):
    faiss: int = Field(gt=0)
    blas: int = Field(gt=0)


class OfflineConfig(StrictModel):
    dataset: DatasetConfig
    paths: PathsConfig
    threads: ThreadConfig
    split: SplitConfig = Field(default_factory=SplitConfig)
    verification: VerificationConfig = Field(default_factory=VerificationConfig)
    build: BuildConfig = Field(default_factory=BuildConfig)


def load_config(path):
    path = Path(path).resolve()
    config = OfflineConfig.model_validate(yaml.safe_load(path.read_text("utf-8")))
    config.dataset.source_path = str((path.parent / config.dataset.source_path).resolve())
    config.paths.prepared = str((path.parent / config.paths.prepared).resolve())
    config.paths.index = str((path.parent / config.paths.index).resolve())
    locations = [Path(config.dataset.source_path), Path(config.paths.prepared), Path(config.paths.index)]
    for i, first in enumerate(locations):
        for second in locations[i + 1:]:
            if first == second or first in second.parents or second in first.parents:
                raise ValueError("Source, prepared and index directories must not overlap")
    return config
