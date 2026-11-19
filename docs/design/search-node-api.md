# Search node API v1

Implemented: fixed and adaptive search, calibrated selection binding, versioned
health scoring, status, configuration, and logs.
This extends the original online-service contract with node identity and read-only
status/config endpoints. It does not add a client nprobe override.

## POST /search

`Content-Type: application/json`. Exactly two fields:

- `request_id`: caller-generated string of 1-128 characters, unique per invocation.
- `vector`: JSON numeric array with exactly the manifest dimension; no strings,
  booleans, nonfinite numbers, float32 overflow, or nested arrays.

Always top 10. Additional fields (including `k` and `nprobe`) return 422.
Success returns `node_id`, `service_run_id`, `request_id`, `ids`, `distances`,
`nprobe`, dispatch-time `policy_version`, and `timing_ms` containing `queue`, `search`, and `service`.

Queue time includes enqueue-to-native-start scheduling. Service time is queue plus
search; it excludes parsing, preparation, serialization and network delivery.
L2 distances are squared distances in ascending order. Inner-product similarities
use the same `distances` field and are descending. Missing neighbors are removed
with their scores; a successful response may contain fewer than ten results.

Errors contain the same node/run/request identities and
`error: {code: string, message: string}`. Unavailable request IDs are null.

| HTTP | Code |
|---|---|
| 415 | unsupported_media_type |
| 422 | invalid_query |
| 503 | queue_full, not_ready, stopping, observation_failed |
| 500 | search_failed, invalid_search_result |

Successful replies and application errors include these headers.

| Header | Value |
|---|---|
| `X-Node-Run-Id` | The node's `service_run_id`. A restart generates a new ID. |
| `X-Node-Health` | The cached health score, formatted to two decimal places. |
| `X-Node-Health-Seq` | The sequence number of that cached score within the current run. |

With health enabled, the node takes the first sample during startup and refreshes
it every `health_header_refresh_s` seconds (default `0.1`). Search replies and
`GET /status` share the score and sequence from that sample. Several replies can
carry the same sequence. With health disabled, replies include only the run ID header.
A disconnected client may receive no headers.

The server never retries or deduplicates. Every invocation gets an independent
internal observation ID, even if a caller reuses a request ID. A disconnected
queued request is skipped; an already-dispatched native search finishes and is
recorded. The service does not interpret elapsed time as a client disconnect.

## GET /health

200 when ready; 503 otherwise. Fields: `ready`, `node_id`, `service_run_id`,
`index_id`, `mode`, `current_nprobe`, `reason`. Queue fullness alone does not
change readiness. Before startup completes, the port may not yet be listening.

## GET /config

Public metadata: `schema_version`, node/run identity, complete index manifest,
`mode`, `k`, `current_nprobe`, `queue_capacity`, `faiss_threads`, `blas_threads`.
No local artifact or log paths are exposed.
Also returns candidate_nprobes, quality_floor (null for an uncalibrated demo),
controller settings and health configuration. These contain no artifact paths.

## GET /status

Returns 200 with a snapshot even while the runtime is stopping, if the HTTP
connection is still served. Availability must be read from `ready`/`accepting`.
With health enabled, the score, queue and worker measurements, and recent window
describe the latest periodic sample. Readiness, the current search policy, and
cumulative counters reflect the node at the time of the request. With health
disabled, the node takes a fresh snapshot for each request.

| Field | Meaning |
|---|---|
| schema_version | 1 |
| node_id / service_run_id / index_id | Node, process incarnation, immutable index identity |
| sequence / sampled_at_utc / sampled_ns | Sample sequence, UTC time, and service-relative monotonic time. The sequence advances when the node takes a new sample. |
| ready / accepting / reason | Operational availability |
| queue_depth / queue_capacity | Pending entries, including cancelled entries awaiting dequeue; excludes active search |
| worker_busy | True from dispatch through result collection |
| oldest_waiting_ms | Age of oldest live queued task; null if none |
| active_dispatch_elapsed_ms | Time since dispatch, including executor scheduling; null if idle |
| mode / current_nprobe / policy_version | Current policy; version increments on each actual change |
| candidate_nprobes / quality_floor | Configured calibrated choices and mean recall floor |
| recent.window_s / sample_count | Successful-search completion window and sample size |
| recent.p95_queue_ms / p95_search_ms / p95_service_ms | Nearest-rank percentiles; null for an empty window |
| counters | Cumulative received/admitted/rejected/completed/search_errors/cancelled_before_search/client_cancellations_observed |
| rejected_by_code | Cumulative rejection counts by reason |
| health_score / health_metric_version | Configured weighted-pressure-v1 score; null without health config |
| health_components / service_budget_ms | Normalized inputs and node-local budget |
| recent.outcome_count / failure_count / late_success_count | Eligible terminal outcomes, failures and successful searches beyond the local budget |
| last_control_reason / overload_at_floor | Latest decision and inability to descend further under pressure |

The successful-search latency window is not an SLO success rate. Use the outcome
counters and client records as well. Windows are `(now-window, now]`; successful
searches after disconnect remain included. Unfinished work is exposed separately.
The node-local budget is not a client deadline. See [health/control definitions](health-and-control.md)
for windows, denominators, cold-start semantics and the research status of weights.

## Artifact contract

See online-search-service.md Section 6. The implemented loader requires `index_id`
to equal `sha256:` plus `index_sha256`, matching the offline design. It verifies
checksum, index/quantizer type and metadata, trained state, and exactly the row-ID
set `0..vector_count-1`. Indexes must be trusted local offline artifacts. Shared
query preprocessing handles normalization; the API never normalizes separately.

## Configuration and execution

Use `python -m vdb.service.main --config PATH`, optionally with `--node-id ID`,
`--host HOST`, `--port PORT`, and `--faiss-threads COUNT`. Supplied options
override the YAML and are included in the run manifest's resolved configuration.
Artifact and output paths resolve relative to the YAML. The config rejects
unknown keys and supports `mode: fixed` or `mode: adaptive`. Required values:
node ID, index paths, initial nprobe, queue capacity, FAISS/BLAS threads, output root.
Operational defaults: localhost:8000, 10-second status window, 30-second shutdown
grace, telemetry buffer 10000/batch 256/flush 0.5 seconds. These are not calibrated
experimental targets. One process owns one native search executor and log writer.
Adaptive mode additionally requires controller settings and selection_path pointing
to a complete selected artifact with its stage.json. Startup verifies its checksum,
index/dataset identity, measured recall floor, and every configured candidate.
Health control requires health.budget_ms; latency control requires lower/upper_ms.
Fixed mode may also bind to a selection. No live mutation endpoint is added.

Use the CLI to set native thread environment before importing numerical libraries.
Embedded users must set that environment themselves before importing the core.
