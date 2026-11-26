"""Run records for proxy requests and node transitions."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from time import monotonic

from vdb.service.config import TelemetryConfig
from vdb.service.telemetry import Telemetry
from .routing import NodeView


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProxyTelemetry(Telemetry):
    kinds = ("requests", "nodes")
    run_id_field = "proxy_run_id"

    def __init__(self, root, run_id, on_failure):
        super().__init__(root, run_id, TelemetryConfig(), on_failure, label="proxy")


@dataclass
class SearchEvent:
    policy: str
    received_at: float = field(default_factory=monotonic)
    received_at_utc: str = field(default_factory=utc_now)
    request_id: str | None = None
    candidates: tuple[str, ...] = ()
    node_id: str | None = None
    decision_rule: str | None = None
    view: tuple[NodeView, ...] = ()
    # Keep the expected run ID and the ID that actually came back.
    assigned_node_run_id: str | None = None
    node_run_id: str | None = None
    node_health: float | None = None
    node_health_seq: int | None = None
    outcome: str | None = None
    http_status: int | None = None
    node_http_status: int | None = None
    body_read_ms: float | None = None
    routing_ms: float | None = None
    upstream_ms: float | None = None
    event_loop_lag_ms: float | None = None

    def record(self) -> dict:
        total_ms = (monotonic() - self.received_at) * 1000
        record = asdict(self)
        del record["received_at"]
        record["total_ms"] = total_ms
        record["overhead_ms"] = total_ms - self.upstream_ms if self.upstream_ms is not None else None
        return record
