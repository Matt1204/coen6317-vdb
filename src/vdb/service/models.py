"""Event-loop-owned request state and immutable worker outcomes."""

import asyncio
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4


@dataclass
class RequestContext:
    received_ns: int
    observation_id: str = field(default_factory=lambda: str(uuid4()))
    request_id: str | None = None
    enqueued_ns: int | None = None
    dispatched_ns: int | None = None
    search_started_ns: int | None = None
    search_finished_ns: int | None = None
    observation_added_ns: int | None = None
    terminal_ns: int | None = None
    queue_depth_after_enqueue: int | None = None
    nprobe_used: int | None = None
    policy_version_used: int | None = None
    client_cancelled: bool = False
    cancellation_reason: str | None = None
    finalized: bool = False


@dataclass
class SearchTask:
    context: RequestContext
    prepared_query: Any
    result_future: asyncio.Future
    state: str = "queued"


@dataclass(frozen=True)
class WorkerOutcome:
    result: Any
    error_code: str | None
    search_started_ns: int
    search_finished_ns: int


@dataclass(frozen=True)
class Reply:
    status: int
    body: dict
