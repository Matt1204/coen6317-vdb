"""Proxy YAML and expected index identity validation."""

from pathlib import Path
import re
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator, model_validator
import yaml


Policy = Literal["round_robin", "p2c_inflight", "health_p2c", "health_p2c_tolerant"]
# Each URL gives the node's address. The proxy adds the endpoint path.
ORIGIN = re.compile(r"http://(?:\[[0-9a-f:.]+\]|[^:/\[\]?#@\\\s\x00-\x1f\x7f]+)(?::[0-9]+)?/?",
                    re.IGNORECASE)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class NodeConfig(StrictModel):
    id: str = Field(pattern=r"\S")
    url: str

    @field_validator("id")
    @classmethod
    def validate_header_value(cls, value: str) -> str:
        if value != value.strip(" \t") or re.search(r"[\x00-\x1f\x7f]", value):
            raise ValueError("Node ID cannot contain HTTP header control characters or surrounding spaces")
        return value

    @field_validator("url")
    @classmethod
    def normalize_origin(cls, value: str) -> str:
        if not ORIGIN.fullmatch(value):
            raise ValueError("Expected an HTTP origin with an optional port and final slash")
        origin = AnyHttpUrl(value)
        if origin.port == 0:
            raise ValueError("Upstream port must be between 1 and 65535")
        return str(origin).removesuffix("/")


class PollConfig(StrictModel):
    interval_ms: int = Field(gt=0)
    timeout_ms: int = Field(gt=0)
    down_after_failures: int = Field(gt=0)


class HealthConfig(StrictModel):
    stale_after_ms: int = Field(gt=0)
    deadband: float = Field(ge=0, le=100)


class UpstreamConfig(StrictModel):
    connect_timeout_ms: int = Field(gt=0)
    request_timeout_ms: int = Field(gt=0)
    max_connections_per_node: int = Field(gt=0)
    max_keepalive_connections_per_node: int = Field(gt=0)

    @model_validator(mode="after")
    def keepalive_fits(self):
        if self.max_keepalive_connections_per_node > self.max_connections_per_node:
            raise ValueError("Keep-alive limit exceeds the per-node connection cap")
        return self


class ProxyConfig(StrictModel):
    proxy_id: str = Field(pattern=r"\S")
    host: str = Field(pattern=r"\S")
    port: int = Field(ge=1, le=65535)
    policy: Policy
    seed: int
    nodes: list[NodeConfig] = Field(min_length=1)
    poll: PollConfig
    health: HealthConfig
    upstream: UpstreamConfig
    output_root: str = Field(min_length=1)

    @model_validator(mode="after")
    def unique_nodes(self):
        if len({node.id for node in self.nodes}) != len(self.nodes):
            raise ValueError("Node IDs must be unique")
        # Compare normalized URLs so an explicit default port still counts as the same address.
        if len({node.url for node in self.nodes}) != len(self.nodes):
            raise ValueError("Upstream origins must be unique")
        return self


def load_config(path: str, policy: Policy | None = None) -> ProxyConfig:
    source = Path(path).resolve()
    config = ProxyConfig.model_validate(yaml.safe_load(source.read_text("utf-8")))
    resolved = config.model_dump()
    resolved["output_root"] = str((source.parent / config.output_root).resolve())
    if policy is not None:
        resolved["policy"] = policy
    return ProxyConfig.model_validate(resolved)
