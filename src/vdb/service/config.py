"""Strict fixed-mode configuration. Adaptive mode awaits calibration."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
import yaml


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class IndexConfig(StrictModel):
    path: str
    manifest_path: str


class HttpConfig(StrictModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)


class TelemetryConfig(StrictModel):
    buffer_records: int = Field(default=10000, gt=0)
    batch_records: int = Field(default=256, gt=0)
    flush_interval_s: float = Field(default=0.5, gt=0)

    @model_validator(mode="after")
    def batch_fits(self):
        if self.batch_records > self.buffer_records:
            raise ValueError("Telemetry batch exceeds buffer")
        return self


class ServiceConfig(StrictModel):
    node_id: str = Field(min_length=1, max_length=128)
    index: IndexConfig
    http: HttpConfig = Field(default_factory=HttpConfig)
    mode: Literal["fixed"]
    initial_nprobe: int = Field(gt=0)
    queue_capacity: int = Field(gt=0)
    faiss_threads: int = Field(gt=0)
    blas_threads: int = Field(gt=0)
    output_root: str
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    shutdown_grace_s: float = Field(default=30.0, gt=0)
    status_window_s: float = Field(default=10.0, gt=0)


def load_config(path) -> ServiceConfig:
    path = Path(path).resolve()
    config = ServiceConfig.model_validate(yaml.safe_load(path.read_text("utf-8")))
    for name in ("path", "manifest_path"):
        target = (path.parent / getattr(config.index, name)).resolve()
        if not target.is_file():
            raise ValueError(f"Missing index artifact: {target}")
        setattr(config.index, name, str(target))
    config.output_root = str((path.parent / config.output_root).resolve())
    return config
