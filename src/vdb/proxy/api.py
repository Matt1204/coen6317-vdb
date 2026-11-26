"""Proxy HTTP forwarding and application lifecycle."""

import asyncio
from collections import Counter
from collections.abc import Callable
from contextlib import AsyncExitStack, asynccontextmanager
import json
import logging
from time import monotonic
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
import httpx
from starlette.requests import ClientDisconnect

from vdb.search_core.manifest import IndexIdentity
from .config import ProxyConfig
from .poller import poll_node
from .routing import Node, Router
from .telemetry import ProxyTelemetry, SearchEvent, utc_now


logger = logging.getLogger("uvicorn.error")
MAX_REQUEST_BYTES = 1_048_576
REPLY_HEADERS = {b"content-type", b"x-node-run-id", b"x-node-health", b"x-node-health-seq"}
ERRORS = {
    "observation_failed": (503, "Proxy observation is unavailable."),
    "request_too_large": (413, "Search request exceeds 1 MiB."),
    "no_available_node": (503, "No search node is available."),
    "proxy_busy": (503, "No available search node has a free proxy slot."),
    "upstream_timeout": (504, "Search node request timed out."),
    "upstream_unreachable": (502, "Could not connect to the search node."),
    "upstream_failed": (502, "Search node request failed."),
    "upstream_run_mismatch": (502, "Search node replied with an unexpected run ID."),
}


class ProxyRuntime:
    def __init__(self, config: ProxyConfig, expected: IndexIdentity):
        self.config = config
        self.expected = expected
        self.run_id = str(uuid4())
        self.nodes = {node.id: Node(node, self.record_transition) for node in config.nodes}
        self.router = Router(config)
        self.search_clients: dict[str, httpx.AsyncClient] = {}
        self.request_timeout_s = config.upstream.request_timeout_ms / 1000
        self.handlers: set[asyncio.Task] = set()
        self.received = 0
        self.outcomes: Counter[str] = Counter()
        self.telemetry: ProxyTelemetry | None = None
        self.started_at: str | None = None
        self.event_loop_lag_ms: float | None = None
        self.accepting = False
        self.failure_reason: str | None = None
        self.on_fatal: Callable[[], None] | None = None

    def health(self) -> dict:
        up_nodes = sum(node.state == "up" for node in self.nodes.values())
        return {
            "ready": self.admitting and up_nodes > 0,
            "up_nodes": up_nodes,
            "proxy_id": self.config.proxy_id,
            "proxy_run_id": self.run_id,
        }

    def status(self) -> dict:
        now = monotonic()
        return {
            **self.health(),
            "schema_version": 1,
            "policy": self.config.policy,
            "index_id": self.expected.index_id,
            "event_loop_lag_ms": self.event_loop_lag_ms,
            "nodes": [node.snapshot(now) for node in self.nodes.values()],
        }

    @property
    def admitting(self) -> bool:
        return self.accepting and not self.telemetry.failed.is_set()

    def fail(self, reason: str, error: BaseException | None = None):
        if self.failure_reason is None:
            self.failure_reason = reason
            self.accepting = False
            logger.error("Proxy run failed: %s", reason, exc_info=error)
            if self.on_fatal is not None:
                self.on_fatal()

    def background_done(self, task: asyncio.Task):
        error = task.exception() if not task.cancelled() else None
        if self.accepting:
            self.fail(f"background_task_failed: {task.get_name()}", error)

    def record_transition(self, record: dict):
        self.telemetry.emit("nodes", {**record, "changed_at_utc": utc_now()})

    def record_search(self, event: SearchEvent):
        if event.outcome is None:
            self.fail("missing_terminal_records")
            return
        event.event_loop_lag_ms = self.event_loop_lag_ms
        self.outcomes[event.outcome] += 1
        self.telemetry.emit("requests", event.record())

    def manifest(self, status: str) -> dict:
        return {
            "schema_version": 1,
            "proxy_id": self.config.proxy_id,
            "proxy_run_id": self.run_id,
            "resolved_config": self.config.model_dump(),
            "index_id": self.expected.index_id,
            "started_at_utc": self.started_at,
            "ended_at_utc": None if status == "running" else utc_now(),
            "status": status,
            "observation_complete": status == "complete",
            "counters": {"received": self.received, "outcomes": dict(self.outcomes)},
            "failure_reason": self.failure_reason,
        }

    async def close_telemetry(self):
        telemetry = self.telemetry
        if telemetry.directory is None:
            return
        # Count log rows after the writer finishes so buffered rows are included.
        await telemetry.drain()
        if telemetry.failed.is_set():
            self.fail(telemetry.failure_reason)
        if self.received != sum(self.outcomes.values()) or self.received != telemetry.written["requests"]:
            self.fail("missing_terminal_records")
        await telemetry.finalize(self.manifest("failed" if self.failure_reason else "complete"))
        if telemetry.failed.is_set():
            self.fail(telemetry.failure_reason)

    def error(self, event: SearchEvent, code: str) -> Response:
        status, message = ERRORS[code]
        event.outcome, event.http_status = code, status
        payload = {"proxy_id": self.config.proxy_id, "request_id": event.request_id,
                   "error": {"code": code, "message": message}}
        return Response(json.dumps(payload), status_code=status, media_type="application/json")


def _request_id(body: bytes) -> str | None:
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return None
    value = payload.get("request_id") if isinstance(payload, dict) else None
    return value if isinstance(value, str) and 1 <= len(value) <= 128 else None


async def _disconnected(request: Request):
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _sample_event_loop_lag(runtime: ProxyRuntime, interval_s: float = 0.1):
    scheduled = monotonic() + interval_s
    while True:
        await asyncio.sleep(max(0.0, scheduled - monotonic()))
        now = monotonic()
        runtime.event_loop_lag_ms = max(0.0, (now - scheduled) * 1000)
        scheduled += interval_s
        if scheduled < now:
            scheduled = now + interval_s


def _reply_health(headers: httpx.Headers) -> tuple[float | None, int | None]:
    score_text = headers.get("x-node-health", "")
    try:
        score = float(score_text) if "_" not in score_text else None
    except ValueError:
        score = None
    if score is not None and not 0 <= score <= 100:
        score = None
    sequence_text = headers.get("x-node-health-seq", "")
    try:
        sequence = int(sequence_text) if sequence_text.isascii() and sequence_text.isdecimal() else None
    except ValueError:
        sequence = None
    return score, sequence or None


async def _exchange(runtime: ProxyRuntime, request: Request, body: bytes, event: SearchEvent):
    headers = {"Accept-Encoding": b"identity"}
    content_type = request.headers.get("content-type")
    if content_type is not None:
        headers["Content-Type"] = content_type.encode("latin-1")
    started = monotonic()
    try:
        async with asyncio.timeout(runtime.request_timeout_s):
            async with runtime.search_clients[event.node_id].stream(
                "POST", "/search", content=body, headers=headers,
            ) as reply:
                # Save the status and headers in case the body times out.
                event.node_http_status = reply.status_code
                event.node_run_id = reply.headers.get("x-node-run-id")
                event.node_health, event.node_health_seq = _reply_health(reply.headers)
                await reply.aread()
                return reply, monotonic()
    finally:
        event.upstream_ms = (monotonic() - started) * 1000


async def _exchange_or_disconnect(runtime: ProxyRuntime, request: Request, body: bytes, event: SearchEvent):
    forward = asyncio.create_task(_exchange(runtime, request, body, event))
    watcher = asyncio.create_task(_disconnected(request))
    tasks = (forward, watcher)
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        # Give the disconnect priority if the reply finishes at the same time.
        if watcher in done:
            raise ClientDisconnect()
        return forward.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _forward(runtime: ProxyRuntime, request: Request, node: Node, revision: int,
                   body: bytes, event: SearchEvent) -> Response:
    try:
        reply, received_at = await _exchange_or_disconnect(runtime, request, body, event)
    except httpx.PoolTimeout:
        return runtime.error(event, "proxy_busy")
    except (TimeoutError, httpx.TimeoutException):
        return runtime.error(event, "upstream_timeout")
    except httpx.ConnectError:
        if node.revision == revision and node.state == "up":
            node.transition("down", "connect_failed")
        return runtime.error(event, "upstream_unreachable")
    except httpx.RequestError:
        return runtime.error(event, "upstream_failed")

    # The node can restart while we wait for a reply. Check the run that took
    # the request, and update the node only if it has stayed up in that run.
    current = node.revision == revision and node.state == "up"
    if event.node_run_id is None or event.node_run_id != event.assigned_node_run_id:
        if current:
            node.transition("unverified", "run_mismatch")
        return runtime.error(event, "upstream_run_mismatch")
    if current and event.node_health_seq is not None:
        node.observe_health(event.node_health, event.node_health_seq, "response", received_at)

    response = Response(reply.content, status_code=reply.status_code)
    response.raw_headers.extend((name.lower(), value) for name, value in reply.headers.raw
                                if name.lower() in REPLY_HEADERS)
    response.raw_headers.append((b"x-proxy-node", node.config.id.encode("utf-8")))
    event.outcome, event.http_status = "node_response", reply.status_code
    return response


async def _serve_search(runtime: ProxyRuntime, request: Request) -> Response:
    event = SearchEvent(runtime.config.policy)
    handler = asyncio.current_task()
    runtime.handlers.add(handler)
    runtime.received += 1
    reserved = None
    try:
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > MAX_REQUEST_BYTES:
                event.body_read_ms = (monotonic() - event.received_at) * 1000
                return runtime.error(event, "request_too_large")
            payload.extend(chunk)
        body = bytes(payload)
        event.body_read_ms = (monotonic() - event.received_at) * 1000
        routing_started = monotonic()
        # Read the ID for the log. The node validates the query.
        event.request_id = _request_id(body)
        if not runtime.admitting:
            return runtime.error(event, "observation_failed")

        # Choose and reserve together so another request sees this slot in use.
        now = monotonic()
        event.view = tuple(node.view(now) for node in runtime.nodes.values() if node.state == "up")
        limit = runtime.config.upstream.max_connections_per_node
        eligible = tuple(view for view in event.view if view.inflight < limit)
        decision = runtime.router.choose(eligible)
        if decision.node_id is None:
            event.routing_ms = (monotonic() - routing_started) * 1000
            return runtime.error(event, "proxy_busy" if event.view else "no_available_node")
        event.node_id, event.candidates, event.decision_rule = decision.node_id, decision.candidates, decision.rule
        node = runtime.nodes[decision.node_id]
        node.inflight += 1
        reserved = node
        event.assigned_node_run_id = node.run_id
        event.routing_ms = (monotonic() - routing_started) * 1000
        return await _forward(runtime, request, node, node.revision, body, event)
    except ClientDisconnect:
        event.outcome = "client_cancelled"
        return Response(status_code=499)
    except asyncio.CancelledError:
        event.outcome = "shutdown_cancelled"
        runtime.fail("handler_shutdown_timeout")
        raise
    finally:
        if reserved is not None:
            reserved.inflight -= 1
        runtime.record_search(event)
        runtime.handlers.remove(handler)


def create_app(runtime: ProxyRuntime) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loop = asyncio.get_running_loop()
        runtime.started_at = utc_now()
        runtime.telemetry = ProxyTelemetry(runtime.config.output_root, runtime.run_id,
                                           lambda reason: loop.call_soon_threadsafe(runtime.fail, reason))
        try:
            await asyncio.to_thread(runtime.telemetry.start, runtime.manifest("running"))
            async with AsyncExitStack() as resources:
                # Give health checks their own connections so they run when search slots are full.
                connections = len(runtime.nodes)
                poll_limits = httpx.Limits(max_connections=connections, max_keepalive_connections=connections)
                poll_client = await resources.enter_async_context(httpx.AsyncClient(
                    limits=poll_limits, timeout=None, trust_env=False, follow_redirects=False,
                ))
                upstream = runtime.config.upstream
                search_limits = httpx.Limits(max_connections=upstream.max_connections_per_node,
                                             max_keepalive_connections=upstream.max_keepalive_connections_per_node)
                timeout = httpx.Timeout(None, connect=upstream.connect_timeout_ms / 1000, pool=0.0)
                for node_id, node in runtime.nodes.items():
                    transport = httpx.AsyncHTTPTransport(limits=search_limits, retries=0, trust_env=False)
                    runtime.search_clients[node_id] = await resources.enter_async_context(httpx.AsyncClient(
                        base_url=node.config.url, timeout=timeout, transport=transport,
                        trust_env=False, follow_redirects=False,
                    ))
                tasks = []
                try:
                    tasks.append(asyncio.create_task(
                        _sample_event_loop_lag(runtime), name="proxy-event-loop-lag"
                    ))
                    for node in runtime.nodes.values():
                        tasks.append(asyncio.create_task(poll_node(
                            poll_client, node, runtime.expected, runtime.config.poll,
                        ), name=f"poll-{node.config.id}"))
                    for task in tasks:
                        task.add_done_callback(runtime.background_done)
                    runtime.accepting = True
                    yield
                finally:
                    runtime.accepting = False
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    # Let cancelled searches release their slots and log the outcome before closing.
                    await asyncio.gather(*runtime.handlers, return_exceptions=True)
        except BaseException as error:
            runtime.fail("lifespan_failed", error)
            raise
        finally:
            await runtime.close_telemetry()

    app = FastAPI(title="COEN 6317 Search Proxy", version="0.1.0", lifespan=lifespan)

    @app.get("/health")
    async def health():
        state = runtime.health()
        return JSONResponse(state, status_code=200 if state["ready"] else 503)

    @app.get("/status")
    async def status():
        return runtime.status()

    @app.post("/search")
    async def search(request: Request):
        return await _serve_search(runtime, request)

    return app
