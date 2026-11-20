# Distributed routing implementation specification

Implementation is pending. Use this file as the source of truth for routing
behavior, the Python stack, and local deployment. Follow the
[smoke run plan](distributed-routing-run-plan.md) for the build order.

The repo already has an HTTP search node. Each node loads one FAISS IVF-Flat
index, admits queries to a bounded queue, and runs one search at a time. A client
will send the existing `POST /search` payload to the new proxy. The proxy will
select one replica and forward the request. Each node still computes its own
health score and chooses its own `nprobe`. The existing
[Search node API](search-node-api.md) and [health formula](health-and-control.md)
define those node behaviors. The [routing overview](distributed-routing.md#4-how-the-proxy-knows-how-each-node-is-doing)
has worked examples of scores and in-flight counts.

## 1. Scope and decisions

| Area | Decision |
|---|---|
| Topology | One proxy and a fixed list of replicas. The local template and standard Compose deployment use three replicas. The checkpoint smoke plan exercises a two-node subset. Every replica loads the same full IVF-Flat index. |
| Stack | Python 3.12, FastAPI, Uvicorn with one worker, and HTTPX. Use the project's Pydantic and PyYAML configuration pattern. |
| Deployment | One Docker Compose project on a local machine. The experiment runner is a separate host process. |
| Node signals | The proxy tracks in-flight searches and polls `/status`. Search replies also carry the node's cached health snapshot. |
| Routing | `round_robin` and `health_p2c` share the same eligible nodes and forwarding path. |
| Forwarding | Each client request gets at most one upstream search attempt. Reject immediately when there is no eligible node or the selected node's proxy connections are at capacity. |
| Experiment records | Write structured files under a host run directory. Define the runner contract in Section 7. |

Runner implementation, automated fault injection, multiple proxies, autoscaling,
and cloud deployment are outside this milestone. The proxy holds its routing
state in memory. Use the existing demo index for functional checks. The
[README](../../README.md#run-the-first-search-node) covers environment setup
and demo generation when the artifacts are absent.

## 2. Repository layout

```text
src/vdb/proxy/
  __init__.py                 package marker
  main.py                     CLI and single-worker Uvicorn startup
  config.py                   YAML parsing and validation
  api.py                      HTTP handlers and application lifespan
  routing.py                  node state, health observation, and policy choice
  poller.py                   readiness polling and node verification
  telemetry.py                proxy run files and buffered writer
deploy/
  Dockerfile                  shared Python image
  compose.local.yaml          proxy and three replicas
  proxy.local.yaml            upstream service names and routing settings
  .env.example                local deployment parameters
.dockerignore                 exclude local artifacts, run logs, and virtual environments
```

Declare `httpx` as a runtime dependency in `pyproject.toml`. The current lockfile
already pins it. The proxy reads the small manifest JSON for identity checks.
FAISS imports and the index loader belong to the search node process.

Keep policy selection synchronous in `routing.py`. It consumes immutable copies
of the eligible nodes and returns a node ID, ordered candidate IDs, and a
decision rule. `api.py` owns request lifetimes and in-flight reservations.
`poller.py` owns verification and readiness recovery. HTTP I/O and disk writes
live outside the policy function.

## 3. Search-node changes

### 3.1 Cached health

When health is configured, the node takes its first snapshot after it becomes
ready during startup. A background task replaces the full snapshot every
`health_header_refresh_s` seconds (default `0.1`). Search replies, `/status`, and
the controller reuse that sample. The controller reads it on its own tick.

Each new sample advances the sequence within the current `service_run_id`.
Multiple search replies and polls can carry the same sequence. `/status`
reports live readiness, current policy, and cumulative counters alongside the
sampled score and its inputs. With health disabled, `/status` takes a fresh
snapshot per call. Cancel and await the health sampling task during normal
shutdown and startup cleanup.

### 3.2 Search reply headers

Read the cached sample once in `service/api.py` when building the `JSONResponse`
from a `Reply`, including `503 queue_full`, `422`, `415`, and `500` responses.

| Header | Value |
|---|---|
| `X-Node-Run-Id` | The node's `service_run_id` |
| `X-Node-Health` | The cached score formatted to two decimal places |
| `X-Node-Health-Seq` | The sequence number from that cached score |

Omit both score headers when the cache has no score. The client-disconnect path
can finish without health headers. The existing response status codes and JSON
bodies are the forwarding contract.

### 3.3 CLI and documentation

Add optional node arguments `--node-id`, `--host`, `--port`, and `--faiss-threads`.
In `service/main.py`, load the YAML through the existing `load_config()` first
so artifact paths resolve relative to the YAML. Apply only supplied overrides
to the resolved config and revalidate with `ServiceConfig` before calling
`create_server()`. Map host and port to `http.host` and `http.port`. The
resolved node manifest includes the overrides. The queue, search executor,
controller, and node response bodies use the existing paths.

When implementing, document the options and headers in the
[Search node API](search-node-api.md). Point the routing contract in the older
[distributed integration handoff](distributed-integration.md) here. This
specification governs score freshness, routing policies, and deployment.

## 4. Proxy

### 4.1 Configuration and startup

Use `yaml.safe_load` and strict Pydantic models with unknown keys rejected.
The example lists all required keys. Validate unique, nonempty node IDs, a
nonempty node list, and unique upstream origins after URL normalization. An
origin is `http://host[:port]` with an optional final slash. Validate listener
port `1..65535`, positive integer timings and connection limits, a keep-alive
limit at most the connection cap, and `health.deadband` in `[0, 100]`. Accept
`round_robin` or `health_p2c` for `policy`.

```yaml
proxy_id: proxy-1
host: 0.0.0.0
port: 9000
policy: round_robin
seed: 20261116
nodes:
  - {id: node-1, url: "http://node-1:8000"}
  - {id: node-2, url: "http://node-2:8000"}
  - {id: node-3, url: "http://node-3:8000"}
poll:
  interval_ms: 300
  timeout_ms: 250
  down_after_failures: 3
health:
  stale_after_ms: 500
  deadband: 5.0
upstream:
  connect_timeout_ms: 100
  request_timeout_ms: 2000
  max_connections_per_node: 128
  max_keepalive_connections_per_node: 32
output_root: /srv/vdb/runs
```

```text
python -m vdb.proxy.main --config PATH --index-manifest PATH [--policy NAME]
```

Resolve `output_root` relative to the proxy YAML. Resolve the `--index-manifest`
path relative to the working directory. Apply `--policy` after parsing the YAML
and validate the resolved config before startup. Read `schema_version`,
`index_id`, `index_sha256`, `dataset_id`, `index_type`, `dimension`, `metric`,
`normalization`, and `id_mapping` from the local manifest without importing FAISS.
Require manifest version `1` and `index_id == "sha256:" + index_sha256`, with
a 64-digit lowercase hexadecimal checksum. The replica's existing loader
validates the actual index file. Invalid config or manifest data fails startup.

Use `uvicorn.Server` with one worker and a 10-second graceful shutdown timeout.
In the application lifespan, open the run files first, then create the HTTP
clients and polling tasks. Start with zero verified nodes and accept searches as
nodes become eligible. If startup fails, close resources already opened. An
unexpected poller exit marks the run failed and requests graceful shutdown.

All routing state belongs to one event loop. Configure one Uvicorn worker.
Take the decision snapshot, pick a node, and reserve its in-flight slot together,
without an `await` between those operations. Use a seeded `random.Random` for
`health_p2c` and record the seed and sampled order. Concurrent runs
can still produce different outcomes when requests and polls interleave
differently. See [Uvicorn settings](https://uvicorn.dev/settings/).

### 4.2 Readiness and health updates

Keep one runtime record per configured node for the proxy's lifetime. Initialize
its state to `unverified`, reason to `starting`, counters to zero, and run ID and
health observation to `None`. The record owns the in-flight counter, consecutive
poll failure count, last verified run ID, and a state revision. Increment the
revision whenever state or verified run ID changes. Keep reservations on the same
node record across restarts until their handlers release them.

**Polling.** Start one task per node with an immediate `GET /status`, then poll
on the monotonic interval. Skip missed ticks. One task owns both `/status` and
`/config` for a node and awaits one call at a time. Share a dedicated HTTPX
client with at least one connection slot per configured node. Wrap each call,
including response reads, in the configured `poll.timeout_ms` deadline. Capture
the node revision before a call and discard the result if that revision changed
while awaiting it. This prevents an earlier poll from undoing a more recent
failure or verification change.

Apply the following rules in order to each `/status` result. The expected fields
are `schema_version=1`, `node_id`, `index_id`, `service_run_id`, boolean `ready`,
and positive integer `sequence`. Parse optional health separately.

| Result | State update |
|---|---|
| Timeout, transport error, non-200, or invalid required fields | Increment poll failures. At the threshold, set `down` with reason `poll_failed`. |
| Valid status with mismatched node ID or index ID | Reset poll failures. Set `unverified` with `node_id_mismatch` or `index_mismatch`. |
| Matching identity with `ready=false` | Reset poll failures. Set `down` with reason `not_ready`. |
| Matching identity with `ready=true` and the current `up` run ID | Reset poll failures and observe the score. |
| Matching identity with `ready=true` on startup, recovery, or a new run | Reset poll failures, set `unverified`, then verify via `/config`. Use reason `verifying`, `recovering`, or `restarted` respectively. |

**Verification.** Require HTTP 200 and schema version `1` from `/config`. Its
`node_id` and `service_run_id` must match the status result. Its nested `index`
must match the local manifest fields from Section 4.1. Use `verification_failed`
on a failed `/config` check and try again after the next ready `/status`. Keep
that reason on repeated attempts until their outcome changes. Set `up` with
`reason=null` only after both checks pass. On a new verified run, clear
the old health observation and sequence before accepting the triggering status
score. For the same run, retain the sequence watermark across state changes so
older values cannot replace it. Write `nodes.jsonl` on a state, reason, or
verified-run change. With 300 ms polling, three fast failures take roughly
0.6 to 0.9 seconds to detect. Timeouts can extend detection because each poll
has to finish first.

**Search feedback.** A connection error can set `down` with reason
`connect_failed` only if the node is still `up` at the dispatch revision. Only
successful poll verification can establish a run or return a node to `up`.
An HTTP response such as `503 queue_full` is an outcome for the request and
does not change readiness. Section 4.4 defines replies from an unexpected run.

**Health observations.** Store score, sequence, source (`poll` or `response`),
and proxy-monotonic reception time together. Use the time the poll body was
received even if verification follows. Accept only finite scores in `[0, 100]`
with a strictly increasing positive sequence for the verified run. Only accept
response health while the dispatch revision is current and the response's run
ID equals the dispatch run ID. Ignore missing, malformed, repeated, or older
observations. Score freshness uses `age_ms <= stale_after_ms`, where age is
computed on the proxy's clock. Only state `up` makes a node eligible to route.

### 4.3 Routing policies

Build a snapshot of all `up` nodes in config order from one monotonic timestamp.
Each entry contains `node_id`, `inflight`, `health`, and `health_age_ms`. Build
it before incrementing the selected node's count. The policy returns a chosen
node ID, an ordered list of candidates, and a `decision_rule` for telemetry.
Apply the connection cap after policy selection. A capped node stays in the
eligible view and a rejected decision never causes a second selection.

| Case | Choice and logged rule |
|---|---|
| Empty view | Reject with `503 no_available_node`. Candidate list is empty and `decision_rule` is `null`. |
| One eligible node | Select it with `only_node` and a one-element candidate list. |
| `round_robin` and at least two eligible nodes | Start the cursor at zero. Select `eligible[cursor % len(eligible)]`, then increment the cursor. Log `round_robin` and the selected node as the sole candidate. |
| `health_p2c` and at least two eligible nodes | Call the seeded generator's `sample(eligible, 2)`. Log both candidates in sampled order and the rule below. |

The `health_p2c` comparison uses this rule.

```text
A, B = sample two distinct eligible nodes

if both scores are fresh and abs(A.score - B.score) > deadband:
    return node with the higher score, higher_health
if A.inflight != B.inflight:
    return node with fewer in flight, fewer_inflight
return A, sampled_first
```

With fresh scores of 68 and 72 and a 5-point deadband, the in-flight counts decide.
If the second score rises to 80 and both values are still fresh, the second node
wins on health. Log the candidates in sampled order and which rule made the choice.

### 4.4 Forwarding `POST /search`

Use one long-lived `httpx.AsyncClient` per search node and a separate client for
polling. Configure HTTPX limits with the per-node connection and keep-alive caps,
`trust_env=False`, `follow_redirects=False`, and zero transport retries. In the
search client use `httpx.Timeout(None, connect=connect_timeout_s, pool=0.0)`.
Wrap the request through the full response read in
`asyncio.timeout(request_timeout_s)`. Convert milliseconds to seconds once at
the HTTP boundary. The outer deadline covers reads and writes, and a zero pool
timeout backs up the explicit in-flight cap. See [HTTPX timeout types](https://www.python-httpx.org/advanced/timeouts/),
[HTTPX connection limits](https://www.python-httpx.org/advanced/resource-limits/),
and [Python's total timeout context](https://docs.python.org/3.12/library/asyncio-task.html#asyncio.timeout).

1. Start the request timer and increment `received`. Read `Request.stream()` up
   to `1_048_576` bytes and reject `413 request_too_large` if it exceeds the limit.
   Try `json.loads` only to recover a string `request_id` of 1–128 characters
   from an object. On parse failure, leave the ID `null` and forward the
   original bytes if a node is available. The node validates the query.
2. If observation has failed, reject `503 observation_failed`. Otherwise capture
   the routing view and decision. If the selected node is at its connection cap,
   reject `503 proxy_busy`. Otherwise increment its `inflight` counter and capture
   its verified run ID and state revision before any await.
3. Start the upstream timer and send the original body bytes with the incoming
   `Content-Type` when present. Request `Accept-Encoding: identity`. If the
   reply's `X-Node-Run-Id` is missing or differs from the assigned run, return
   `502 upstream_run_mismatch`. If the assignment is still current, set the
   node `unverified` with reason `run_mismatch` and let polling verify it before
   further routing. This prevents a reply from an unverified process from
   supplying neighbor IDs for the run. A reply that matches its assigned run
   may still be returned after the node has restarted, since that assignment
   was verified for the same index. Its health update is subject to Section 4.2.
4. Return a verified reply's status and body bytes using `Response`. Copy
   `Content-Type`, `X-Node-Run-Id`, `X-Node-Health`, and `X-Node-Health-Seq`
   when present. Add `X-Proxy-Node` for relayed replies. Let HTTPX and Uvicorn
   generate the framing headers. Finalize a single terminal log record and
   release any reserved slot on every exit.

**Disconnects.** Read the entire request body before starting the forwarding
task and an ASGI `http.disconnect` watcher, so only one task consumes the receive
stream at a time. Race them with `asyncio.wait(..., FIRST_COMPLETED)`. If the
watcher wins, including a tie, cancel and await the forward and record
`client_cancelled`. A `ClientDisconnect` raised during the body read has the
same outcome. The handler can use a 499 placeholder for the closed connection.
Log `http_status=null` for this case. Always cancel and await any remaining
child task and release the reservation in `finally`. A FAISS search already
running may still finish. If Uvicorn cancels a live handler during shutdown,
clean up the tasks, log `shutdown_cancelled`, and re-raise `CancelledError`.
See [ASGI disconnect events](https://asgi.readthedocs.io/en/latest/specs/www.html#disconnect-receive-event).

| Condition | Proxy outcome | Client result |
|---|---|---|
| Telemetry failure has stopped admission | `observation_failed` | 503 |
| Request body exceeds the limit | `request_too_large` | 413 |
| No node is `up` | `no_available_node` | 503 |
| No slot on the selected node, or HTTPX raises `PoolTimeout` | `proxy_busy` | 503 |
| Client disconnects | `client_cancelled` | Connection closed |
| Uvicorn cancels the handler during shutdown | `shutdown_cancelled` | No application reply |
| Upstream deadline or HTTPX network timeout | `upstream_timeout` | 504 |
| HTTPX `ConnectError` | `upstream_unreachable` | 502 |
| Other HTTPX transport or response decoding error | `upstream_failed` | 502 |
| Reply has a missing or unexpected run ID | `upstream_run_mismatch` | 502 |
| Reply has the assigned run ID | `node_response` | Original node status and body |

Proxy errors use `{"proxy_id": "...", "request_id": "...", "error": {"code": "...", "message": "..."}}`.
Use the outcome as `error.code` and `null` for an unavailable request ID. Match
`PoolTimeout` before other HTTPX timeouts. A deadline, pool saturation, or node
queue rejection leaves readiness unchanged.

### 4.5 Proxy endpoints

Both endpoints respond with JSON. `ready` is true when the proxy is admitting
work and at least one node is `up`.

- `GET /health` returns `200` if ready and `503` otherwise. Its fields are
  `ready` (boolean), `up_nodes` (integer), `proxy_id`, and `proxy_run_id`.
- `GET /status` returns `200` with the health fields above plus
  `schema_version: 1`, `policy`, expected `index_id`, and `nodes` in config
  order. Each entry has `node_id`, `url`, `state`, `reason`, `run_id`, `inflight`,
  `health`, `health_seq`, `health_age_ms`, `health_source`, and `poll_failures`.
  `run_id` is the last verified run ID or `null`. The health fields describe
  the last accepted observation for that run or are all `null` before one is
  accepted. Report score age even when it exceeds the stale threshold.

Clients use `ready`, state, and the expected index to check the pool. Health
scores and their ages give context for individual routing decisions.

### 4.6 Proxy telemetry and shutdown

Write `<output_root>/proxy-<Montreal-start>/`, for example
`proxy-Nov-20_18-05`. The time is the month, day, hour, and minute in Montreal.
The process still generates a UUID for
`proxy_run_id`, recorded in the manifest and log rows. Add a numbered suffix
if the folder name is already in use.

| File | Contents |
|---|---|
| `manifest.json` | `schema_version`, `proxy_id`, `proxy_run_id`, `resolved_config`, `index_id`, `started_at_utc`, `ended_at_utc`, `status`, `observation_complete`, `counters`, and `failure_reason` |
| `requests.jsonl` | One terminal row per search request received by the handler |
| `nodes.jsonl` | `node_id`, `from_state`, `to_state`, `previous_run_id`, `run_id`, `reason`, and `changed_at_utc` for each transition |

Every JSONL row carries `schema_version: 1`, `proxy_run_id`, and a per-process
increasing `event_seq` assigned before enqueueing. Write UTF-8 and use `null`
for unavailable values. Use the request fields in the example below.
`http_status` is the proxy's intended response status, and `node_http_status`
is the status received from the node, even if the proxy rejects that reply.
Record the assigned run and actual reply run. `node_health` and `node_health_seq`
describe the reply. `view` contains the accepted scores used for the decision.

Record `total_ms` from handler entry through terminal outcome and `upstream_ms`
from the start of the upstream attempt through its response or failure. Set
`overhead_ms = total_ms - upstream_ms` when an attempt ran. These durations use
the proxy's monotonic clock. The runner measures client response time separately.

```json
{
  "schema_version": 1,
  "proxy_run_id": "proxy-run-1",
  "event_seq": 24,
  "request_id": "r-17",
  "received_at_utc": "2026-11-19T15:00:00Z",
  "policy": "health_p2c",
  "candidates": ["node-1", "node-3"],
  "node_id": "node-3",
  "decision_rule": "higher_health",
  "view": [
    {"node_id": "node-1", "inflight": 1, "health": 68.0, "health_age_ms": 38.0},
    {"node_id": "node-2", "inflight": 2, "health": 76.0, "health_age_ms": 24.0},
    {"node_id": "node-3", "inflight": 3, "health": 80.0, "health_age_ms": 26.0}
  ],
  "assigned_node_run_id": "node-3-run-1",
  "node_run_id": "node-3-run-1",
  "node_health": 79.0,
  "node_health_seq": 5521,
  "outcome": "node_response",
  "http_status": 200,
  "node_http_status": 200,
  "total_ms": 3.41,
  "upstream_ms": 3.12,
  "overhead_ms": 0.29
}
```

Use empty candidate and view lists when the handler ends before selection.
For a rejection before forwarding, upstream timing is `null`. For a failed
connection, the selected node and assigned run are known, but reply fields are
`null`. `counters` holds `received` and `outcomes`, a map keyed by the outcomes
in Section 4.4. Increment exactly one outcome counter per terminal row. A
complete run has `received == sum(outcomes.values()) == request row count`.

Follow the [node telemetry implementation](../../src/vdb/service/telemetry.py).
Open the files at startup, then use one writer thread and a bounded
`queue.Queue` with the existing node defaults of 10,000 rows, 256 rows per
batch, and a 0.5 s flush interval. Use `put_nowait` on the event loop and
hand off writer errors using `loop.call_soon_threadsafe`. A full queue or write
error sets a fatal observation state and requests graceful server shutdown.
The CLI exits with an error for a fatal run. File creation or finalization
errors must be visible in process output.

Write the initial manifest with `status=running`, `observation_complete=false`,
and `ended_at_utc=null`. On shutdown, let Uvicorn stop accepting connections
and drain HTTP handlers within its grace period. Track active search tasks
from handler entry to terminal cleanup. In lifespan shutdown, cancel and
await the pollers, then await any handlers that Uvicorn just
cancelled before closing the clients and draining the writer. Write the final
manifest by atomic replacement. Use `complete` and `observation_complete=true`
after a clean drain with complete accounting. Use `failed` for a writer failure, handler
shutdown timeout, or missing terminal records. A process killed before manifest
finalization may leave `running` on disk, which indicates an incomplete run.

## 5. Initial timing and resource settings

These values are starting points. Profile them on the local test machine and
record the values used for each run.

| Setting | Starting value |
|---|---|
| `/status` poll interval | 300 ms per node |
| `/status` or `/config` deadline | 250 ms per call |
| Consecutive failed polls before `down` | 3 |
| Node health header refresh interval | 100 ms |
| Score freshness limit | 500 ms |
| Score deadband | 5 points. A gap of exactly 5 uses in-flight counts. |
| Search connect timeout / total upstream deadline | 100 ms / 2,000 ms |
| Search connections / keep-alive connections | 128 / 32 per node |
| Proxy Uvicorn handler drain / Compose stop grace | 10 s / 20 s |
| Node Compose stop grace with the current 30 s service setting | 70 s |

The node can spend up to `shutdown_grace_s` in each of two sequential drains.
Set the node's Compose grace above twice that value with time to flush logs.
If the field changes, adjust the Compose grace accordingly. See the
[node shutdown notes](distributed-integration.md#current-limitations) and
[Compose stop grace](https://docs.docker.com/reference/compose-file/services/#stop_grace_period).

## 6. Native launch and local Compose deployment

### 6.1 Native launch

Use the [smoke run plan](distributed-routing-run-plan.md) before building
the image. Make copies of the [search-node template](../../configs/service-local.example.yaml)
and [local proxy template](../../configs/proxy-local.example.yaml) in `configs/`
so their relative paths work. Run `node-1`, `node-2`, and `node-3` on ports
`8001`, `8002`, and `8003` with the same demo index. Set `output_root` in each copy
to the same host run directory. Start the proxy with the demo
`--index-manifest` and check `/status` before forwarding.

### 6.2 Image and mounts

Build one image from `deploy/Dockerfile` using `python:3.12-slim`. In
`deploy/compose.local.yaml`, set the build context to `..` and Dockerfile to
`deploy/Dockerfile` relative to that context. Set `WORKDIR /srv/vdb`. Copy and
install `requirements.lock`, then copy `pyproject.toml` and `src/` and install
with `python -m pip install --no-deps .`. Exclude `.git`, `.venv`, `assets`, and
`runs` from the build context using `.dockerignore`. Each service selects its
Python module with a list-form Compose `command` so the process receives stop
signals directly. Build for the host's native architecture. The pinned
[FAISS release](https://pypi.org/project/faiss-cpu/1.16.0/#files) lists Linux
ARM64 and x86-64 wheels. Verify the complete image build and a real index load
on the benchmark host.

| Host path from repo root | Container path | Access |
|---|---|---|
| `configs/` | `/srv/vdb/configs` | Read-only, search nodes |
| `assets/` | `/srv/vdb/assets` | Read-only, nodes and proxy |
| `runs/<run_id>/` | `/srv/vdb/runs` | Read-write, all services |
| `deploy/proxy.local.yaml` | `/srv/vdb/proxy.yaml` | Read-only, proxy |

The left-hand paths are relative to the repo root. In Compose, paths such as
`../assets` and `../runs/${RUN_ID}` resolve from `deploy/`. Precreate the
run output directory. The container paths match the service YAML references
to `../assets` and `../runs`. Mount the selected index, manifest, and calibrated
selection on the nodes. The proxy reads only the manifest.

### 6.3 Services and smoke override

Define `node-1`, `node-2`, `node-3`, and `proxy` in `deploy/compose.local.yaml`.
Use a YAML anchor for common node settings and assign each replica its own
`--node-id`. Start the node processes on `0.0.0.0:8000` inside their containers.
The proxy addresses replicas by Compose service name.

```text
python -m vdb.service.main --config configs/service-${DATASET}-${MODE}.yaml \
  --node-id node-1 --host 0.0.0.0 --port 8000 --faiss-threads ${FAISS_THREADS}

python -m vdb.proxy.main --config /srv/vdb/proxy.yaml \
  --index-manifest assets/derived/${DATASET}/index/index-manifest.json \
  --policy ${POLICY}
```

Publish the proxy as `127.0.0.1:9000:9000` and the nodes as
`127.0.0.1:8001:8000` through `127.0.0.1:8003:8000`. Set node `cpus` from
`NODE_CPUS` and `stop_grace_period` from the budgets in Section 5. The proxy
polls for readiness while the nodes load. Use
[Compose service-name networking](https://docs.docker.com/compose/how-tos/networking/)
and [loopback port publishing](https://docs.docker.com/engine/network/port-publishing/).

`deploy/.env.example` sets `DATASET=sift1m`, `MODE=fixed`, `POLICY=round_robin`,
`NODE_CPUS=1`, and `FAISS_THREADS=1`. Assign a unique `RUN_ID` for each launch.
Allow `MODE=fixed`, `latency`, or `health` using the matching service YAML.
Use the same FAISS and BLAS thread settings across replicas in the policy
comparison. The healthy replicas' FAISS thread count should fit within their CPU
allowance. A slower-replica run applies a recorded lower CPU limit to one node.

Copy the example env file to `deploy/.env` and set the run ID. From the repo
root, render the configuration with
`docker compose --env-file deploy/.env -f deploy/compose.local.yaml config`,
then use the same arguments with `up --build -d`.
For the two-node smoke run, pass a temporary second `-f` file and name `proxy`,
`node-1`, and `node-2` in `up`. Replace the proxy YAML mount at `/srv/vdb/proxy.yaml`
with a two-node config and override its manifest argument to point at the demo.
Mount one fixed-mode demo service YAML with health enabled and point both node
commands at it. Use absolute host source paths in the temporary override. See
[Compose file merge rules](https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/).

Check the actual Docker VM CPU and memory limits before benchmarking. Run one
dataset at a time. Three Deep1M replicas load about 2.9 GiB of index data before
Python, artifacts, and runner overhead. Record both host and container resource
settings and watch for swapping or a runner that falls behind. See
[Docker Desktop resource settings](https://docs.docker.com/desktop/settings-and-maintenance/settings/)
and [Compose CPU limits](https://docs.docker.com/reference/compose-file/services/#cpus).

## 7. Experiment runner contract

Each run starts from a new host directory. Node and proxy processes create their
own subdirectories inside the shared mount, named for the node ID or `proxy` and
the Montreal local start time (month, day, hour, and minute). Read the process
run IDs from the manifests.

```text
runs/<run_id>/
  manifest.json                run configuration and process run IDs
  runner/
    requests.jsonl             one row per scheduled query
    events.jsonl               phase and fault event times
  proxy-<Montreal-start>/
    manifest.json
    requests.jsonl
    nodes.jsonl
  <node_id>-<Montreal-start>/  one directory per node process, including restarts
    manifest.json
    requests.jsonl
    control.jsonl
  summary.json                 metrics derived from the collected records
```

1. Before the scheduled phase, verify the proxy's policy and expected index via
   `/status`, then wait for `ready=true` and all three expected nodes to be `up`.
   Record their initial run IDs, proxy run ID, index and query split IDs, warm-up,
   arrival schedule, deadline, seed, code revision, and effective CPU, memory, and thread
   settings in the run manifest. Use a separate run for the direct-node check.
2. Replay the held-out query schedule with a unique `request_id` per planned
   invocation. Log every planned query, including generator-capacity misses,
   timeouts, and rejections. Store query ID, phase, planned and actual send time,
   completion time, outcome, HTTP status, returned neighbor IDs, node and run
   IDs, and applied `nprobe` when received. Store elapsed times relative to the
   runner's monotonic origin and UTC timestamps for event inspection.
3. Record the time of each phase change and any stop, restart, or CPU-limit
   change. Keep the runner and proxy records even if a deliberately killed node's
   run directory is incomplete. A missing node or proxy row can be an expected
   outcome. Reconcile records by `request_id` and process run ID, and flag
   unexplained gaps.
4. Compute end-to-end latency from scheduled arrival to completion and scheduling
   lag from scheduled arrival to actual send. For the on-time success rate, divide
   the number of valid successful replies received within the configured deadline
   by the number of scheduled queries.
   Report Recall@10 against held-out ground truth for successful replies and for
   the on-time subset. Use the proxy and node files to explain routing choices,
   queuing, search time, and `nprobe` changes. Calculate durations on each
   component's own clock and record the latency percentile convention in the summary.

The [single-node profiler](../../scripts/profile_node.py) demonstrates planned
arrival accounting. The distributed run uses the held-out evaluation split and
joins the proxy and all node runs.

## 8. Build order and acceptance checks

Use the [smoke run plan](distributed-routing-run-plan.md) for the two-node
native and Compose checks. Use temporary HTTP requests or a short driver
script for this milestone.

| Step | Check |
|---|---|
| 1. Node CLI and headers | Start one node with overrides. Check that `/config` reports the resolved node ID and thread count. Verify the health headers on both a valid search and a node error. |
| 2. Native proxy and verification | Start two node processes and the proxy. `/status` shows both nodes as `up` for the expected index with distinct run IDs. Starting with a different valid expected manifest leaves both nodes ineligible. |
| 3. Forwarding and routing | Run the temporary script through both policies. Round robin alternates on a stable pool. The `health_p2c` decision matches the logged candidates, scores, ages, and counts. A node's `422` or `503 queue_full` is relayed unchanged. |
| 4. Failure and recovery | Stop and restart a node. Check its new run ID and `up` transition. A late reply from the old run cannot update the new score. Stop both nodes and verify `503 no_available_node`. |
| 5. Request cleanup and accounting | Check that timeout, client disconnect, and proxy saturation leave the in-flight counts at zero after the requests finish. Confirm at most one forwarding attempt per request. After a graceful stop, confirm matching request records and complete manifests. |
| 6. Compose smoke | Repeat the two-node functional check with the temporary Compose override. Confirm the host log mount, both policies, and replica restart. Verify the standard three-node config renders with `docker compose config`. |

For branches that are difficult to trigger with the demo index, use a temporary
local HTTP stub with the same `/status`, `/config`, and search header contracts.
A delayed reply with a low deadline verifies `504`, and two overlapping requests
with one available slot verify `503 proxy_busy`. Use controlled scores and ages
to exercise the health-score and in-flight comparisons. Return a mismatched run
ID on a search reply and verify `502 upstream_run_mismatch` and poll recovery.
