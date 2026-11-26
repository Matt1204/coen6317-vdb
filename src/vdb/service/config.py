"""Strict service, calibration binding, health and controller configuration."""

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
    host: str = Field(default="127.0.0.1", min_length=1)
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


class HealthConfig(StrictModel):
    budget_ms: float = Field(gt=0)
    queue_weight: float = Field(default=.30, ge=0, le=1)
    latency_weight: float = Field(default=.25, ge=0, le=1)
    age_weight: float = Field(default=.20, ge=0, le=1)
    miss_weight: float = Field(default=.15, ge=0, le=1)
    error_weight: float = Field(default=.10, ge=0, le=1)

    @model_validator(mode="after")
    def weights_sum(self):
        total = sum(getattr(self, name) for name in ("queue_weight", "latency_weight", "age_weight", "miss_weight", "error_weight"))
        if abs(total - 1) > 1e-9:
            raise ValueError("Health weights must sum to one")
        return self


class ControllerConfig(StrictModel):
    algorithm: Literal["latency", "health"]
    candidate_nprobes: list[int] = Field(min_length=1)
    window_s: float = Field(gt=0)
    interval_s: float = Field(gt=0)
    min_samples: int = Field(ge=1)
    cooldown_s: float = Field(ge=0)
    up_cooldown_s: float | None = Field(default=None, ge=0)
    up_max_qps: float | None = Field(default=None, gt=0)
    lower_ms: float | None = Field(default=None, ge=0)
    upper_ms: float | None = Field(default=None, gt=0)
    lower_health: float | None = Field(default=None, ge=0, le=100)
    upper_health: float | None = Field(default=None, ge=0, le=100)
    sustained_down_health: dict[int, float] | None = None

    @model_validator(mode="after")
    def check_policy(self):
        if self.candidate_nprobes != sorted(set(self.candidate_nprobes)) or self.candidate_nprobes[0] < 1:
            raise ValueError("Candidates must be positive, increasing and unique")
        low, high = ((self.lower_ms, self.upper_ms) if self.algorithm == "latency"
                     else (self.lower_health, self.upper_health))
        if low is None or high is None or low >= high:
            raise ValueError("Explicit ordered thresholds are required for the selected algorithm")
        if self.algorithm == "latency" and (
            self.lower_health is not None or self.upper_health is not None or self.sustained_down_health is not None
        ):
            raise ValueError("Health thresholds are inapplicable to latency control")
        if self.algorithm == "health" and (self.lower_ms is not None or self.upper_ms is not None):
            raise ValueError("Latency thresholds are inapplicable to health control")
        for probe, threshold in (self.sustained_down_health or {}).items():
            if probe not in self.candidate_nprobes[1:]:
                raise ValueError("Sustained down thresholds require a candidate above the floor")
            if not low < threshold < high:
                raise ValueError("Sustained down thresholds must fall between lower_health and upper_health")
        return self


class ServiceConfig(StrictModel):
    node_id: str = Field(min_length=1, max_length=128)
    index: IndexConfig
    http: HttpConfig = Field(default_factory=HttpConfig)
    mode: Literal["fixed", "adaptive"]
    initial_nprobe: int = Field(gt=0)
    queue_capacity: int = Field(gt=0)
    faiss_threads: int = Field(gt=0)
    blas_threads: int = Field(gt=0)
    output_root: str
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    shutdown_grace_s: float = Field(default=30.0, gt=0)
    status_window_s: float = Field(default=10.0, gt=0)
    health_header_refresh_s: float = Field(default=0.1, gt=0)
    selection_path: str | None = None
    health: HealthConfig | None = None
    controller: ControllerConfig | None = None

    @model_validator(mode="after")
    def check_mode(self):
        if self.mode == "fixed" and self.controller is not None:
            raise ValueError("Fixed mode must omit controller settings")
        if self.mode == "adaptive":
            if self.controller is None or self.selection_path is None:
                raise ValueError("Adaptive mode requires controller and measured selection artifact")
            if self.initial_nprobe not in self.controller.candidate_nprobes:
                raise ValueError("initial_nprobe must be a calibrated candidate")
            if self.controller.algorithm == "health" and self.health is None:
                raise ValueError("Health control requires an explicit health configuration")
        return self


def load_config(path) -> ServiceConfig:
    path = Path(path).resolve()
    config = ServiceConfig.model_validate(yaml.safe_load(path.read_text("utf-8")))
    for name in ("path", "manifest_path"):
        target = (path.parent / getattr(config.index, name)).resolve()
        if not target.is_file():
            raise ValueError(f"Missing index artifact: {target}")
        setattr(config.index, name, str(target))
    config.output_root = str((path.parent / config.output_root).resolve())
    if config.selection_path is not None:
        target = (path.parent / config.selection_path).resolve()
        if not target.is_file():
            raise ValueError("Missing selection artifact")
        config.selection_path = str(target)
    return config
