"""Poll each node's readiness and verify each eligible process against the index."""

import asyncio
from math import floor
from time import monotonic

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vdb.search_core.manifest import IndexIdentity
from .config import PollConfig
from .routing import Node


class IdentityReply(BaseModel):
    model_config = ConfigDict(strict=True)

    schema_version: int = Field(ge=1, le=1)
    node_id: str = Field(min_length=1)
    service_run_id: str = Field(min_length=1)


class StatusReply(IdentityReply):
    index_id: str = Field(min_length=1)
    ready: bool
    sequence: int = Field(gt=0)
    # A bad or missing score still lets us check whether the node is ready.
    health_score: object = None


class ConfigReply(IdentityReply):
    index: IndexIdentity


async def _get[T: BaseModel](
    client: httpx.AsyncClient, url: str, timeout_s: float, model: type[T]
) -> tuple[T, float] | None:
    try:
        async with asyncio.timeout(timeout_s):
            response = await client.get(url)
            received_at = monotonic()
        if response.status_code == 200:
            return model.model_validate_json(response.content), received_at
    except (TimeoutError, httpx.RequestError, ValidationError):
        return None
    return None


async def _poll_once(
    client: httpx.AsyncClient, node: Node, expected: IndexIdentity, timeout_s: float, failure_limit: int
):
    revision = node.revision
    result = await _get(client, node.config.url + "/status", timeout_s, StatusReply)
    # A search can change the node's state while this check is waiting.
    if node.revision != revision:
        return
    if result is None:
        node.poll_failures += 1
        if node.poll_failures >= failure_limit:
            node.transition("down", "poll_failed")
        return

    status, received_at = result
    node.poll_failures = 0
    if status.node_id != node.config.id:
        node.transition("unverified", "node_id_mismatch")
    elif status.index_id != expected.index_id:
        node.transition("unverified", "index_mismatch")
    elif not status.ready:
        node.transition("down", "not_ready")
    else:
        # Check the index details before a new or returning run takes searches.
        if node.state != "up" or node.run_id != status.service_run_id:
            if not await _verify(client, node, expected, status, timeout_s):
                return
        node.observe_health(status.health_score, status.sequence, "poll", received_at)


async def _verify(
    client: httpx.AsyncClient, node: Node, expected: IndexIdentity, status: StatusReply, timeout_s: float
) -> bool:
    # Keep the last failed check visible while the next attempt is in progress.
    if node.reason != "verification_failed":
        if node.run_id is not None and node.run_id != status.service_run_id:
            reason = "restarted"
        elif node.state == "down" or node.run_id is not None:
            reason = "recovering"
        else:
            reason = "verifying"
        node.transition("unverified", reason)

    revision = node.revision
    result = await _get(client, node.config.url + "/config", timeout_s, ConfigReply)
    if node.revision != revision:
        return False
    if result is not None:
        config, _ = result
        if (config.node_id == status.node_id and config.service_run_id == status.service_run_id
                and config.index == expected):
            node.transition("up", None, verified_run_id=config.service_run_id)
            return True
    node.transition("unverified", "verification_failed")
    return False


async def poll_node(client: httpx.AsyncClient, node: Node, expected: IndexIdentity, settings: PollConfig):
    interval_s = settings.interval_ms / 1000
    timeout_s = settings.timeout_ms / 1000
    tick = monotonic()
    while True:
        await _poll_once(client, node, expected, timeout_s, settings.down_after_failures)
        tick += interval_s
        now = monotonic()
        # A slow reply can push us past several scheduled checks. Skip them.
        if tick < now:
            tick += (floor((now - tick) / interval_s) + 1) * interval_s
        await asyncio.sleep(tick - now)
