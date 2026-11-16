# Online Search Service Design

Implementation status: shared core, fixed/adaptive service, FIFO, telemetry,
latency baseline, multi-metric health controller and read-only status/config
endpoints are implemented. See [search-node API](search-node-api.md) for additive
fields and [health/control](health-and-control.md) for the extended policy.
The latency controller below remains the baseline. Score weights and service
thresholds require controlled evaluation before research claims.

Status: implementation specification. Experimental parameter values require calibration; the interfaces and behavior below are defined for the first implementation.

## Reading guide

- **Project context:** start with the [project overview](overview.md).
- **Teammates:** read Sections 1–4 for the subsystem boundary, execution model, and control loop.
- **Coding agents:** read the entire document for the latency-baseline queue, worker, and records. Implemented additions—`/status`, `/config`, health mode, and selection binding—are in the API and health documents named above.
- This document defines the online service. Dataset preparation, workload generation, experimental phases, and final evaluation belong to other subsystems.
- The earlier design draft is absent from this checkout. Local input artifact inventory: [datasets](../datasets.md). Where earlier draft wording is ambiguous, this document defines the service contract.

## 1. Purpose and scope

The service searches one immutable FAISS IVF-Flat index. It uses a fixed `nprobe`, or adjusts `nprobe` from recent service latency or from the health score. All three modes use the same HTTP path, queue, search implementation, and request instrumentation. Section 4 specifies the latency algorithm. Health mode is specified in [health and control](health-and-control.md).

| In scope | Outside this subsystem |
|---|---|
| Query validation, FIFO admission, single-query execution | Dataset acquisition, index training, ground-truth generation |
| Fixed and adaptive search policies | Recall calculation and selection of calibrated candidates |
| Per-request timing and periodic control | Workload generation, warm-up and measurement phases |
| Structured observation files | Final SLO evaluation, plots, cross-method comparisons |
| Readiness and process shutdown | Cloud deployment, sharding, replication, live configuration changes |

The runner owns client deadlines and end-to-end measurements. The service does not drop a request merely because an experimental latency target has elapsed. It has no experiment-start, reset, or configuration-update endpoint.

### Terminology

| Term | Definition |
|---|---|
| Service run | One service process, identified by `service_run_id` |
| Request | One HTTP search invocation; repeated vectors remain separate requests |
| Search task | A validated query admitted to the application FIFO |
| Search worker | The dispatcher coroutine plus its dedicated execution thread; at most one query executes at a time |
| Search core | Shared synchronous index-loading, query-preparation, and search code used offline and online |
| Observation | A completed search's timing and applied `nprobe`, used by the controller |
| Service latency | Time from successful enqueue to search completion; excludes HTTP parsing and response delivery |
| Terminal record | One final server-side execution record for a request; not proof of client receipt |

## 2. Architecture

One process contains an event loop, one persistent search thread, and one log-writer thread. FAISS native thread settings are explicit configuration; a single search worker does not imply one native computation thread.

```mermaid
flowchart LR
    Client[Client / Runner]
    subgraph Service[Online Search Service]
        API[HTTP API]
        Queue[Waiting Queue]
        Search[Search Worker + FAISS Index]
        Control[Controller]
        Obs[Observations + Logs]
        API -->|Validated query| Queue
        Queue -->|FIFO| Search
        Search -->|Result| API
        Search -->|Latency| Obs
        Obs -->|Recent latency window| Control
        Control -->|nprobe for next search| Search
        Control -->|Decision record| Obs
    end
    Client -->|Search request| API
    API -->|Search response| Client
```

The top path executes requests; the lower feedback path adjusts search effort. Observations also preserve request outcomes and periodic service state. Thread ownership and file-writing details are specified below.

### Ownership rules

- The event loop owns task state, counters, policy state, and the observation window. No other thread mutates them.
- The dispatcher uses a dedicated executor with exactly one thread. It awaits each submitted call before submitting another. Do not fill an executor's internal queue with application tasks.
- The search thread receives a prepared query and an immutable `nprobe` snapshot. It returns a result; it does not access the policy or task future.
- The writer consumes immutable record snapshots through a thread-safe queue. It never mutates request state.
- No blocking FAISS call, blocking queue operation, or file write runs on the request event loop.

## 3. Request execution

1. The API assigns an internal `observation_id`, records receipt time, and validates the JSON body.
2. Shared query preparation converts the vector to contiguous float32 and applies the index's declared preprocessing.
3. The API checks readiness and calls nonblocking FIFO admission. A full queue produces an immediate 503; the API never waits outside the queue for capacity.
4. The dispatcher removes the oldest task. It skips tasks whose client cancellation was observed before dispatch.
5. Without an intervening `await`, the dispatcher marks the task dispatched, snapshots `current_nprobe`, and submits it to the search thread.
6. The search thread records start/end timestamps around the search-core call. After completion, the dispatcher adds a successful-search observation, emits a terminal request record, and resolves the result future.
7. The API returns the result if the client remains connected. Client receipt is measured by the runner.

The policy snapshot in step 5 is the logical search-start boundary. Native execution starts slightly later; that scheduling gap belongs to queue latency. A later policy update cannot alter an already-dispatched task. Waiting tasks use the policy selected when they are dispatched, not when they were enqueued.

### Request and control sequence

```mermaid
sequenceDiagram
    participant Client as Client / Runner
    participant API as HTTP API
    participant Queue as Waiting Queue
    participant Worker as Search Worker
    participant Control as Controller / Policy
    participant Obs as Observations / Logs

    Client->>API: POST /search
    API->>API: Validate and prepare query
    API->>Queue: Try enqueue
    alt Queue full
        Queue-->>API: Reject admission
        API->>Obs: Record rejected request
        API-->>Client: 503 queue_full
    else Admitted
        Note over API: Await result without blocking other requests
        Worker->>Queue: Take oldest task when idle
        Queue-->>Worker: Query task
        Worker->>Control: Read current nprobe
        Control-->>Worker: nprobe snapshot
        Worker->>Worker: Execute FAISS search
        Worker->>Obs: Add latency observation and terminal record
        Worker-->>API: Resolve result future
        API-->>Client: IDs, distances, nprobe, timings
    end

    opt Adaptive mode: independent periodic tick
        Control->>Obs: Read recent successful-search window
        Obs-->>Control: Service latency samples
        Control->>Control: Evaluate p95, bounds, and cooldown
        Control->>Control: Update current nprobe or hold
        Control->>Obs: Record decision
        Note over Worker,Control: Updated value applies to later dispatches
    end
```

The periodic tick runs independently of request completion; its placement after the response illustrates one possible ordering. Cancellation and execution failures follow the rules below.

### Admission and cancellation

Use `asyncio.Queue(maxsize=queue_capacity)`. Capacity counts pending queue entries, excluding the dispatched query. Canceled entries remain in FIFO order until removed; they may occupy a slot briefly. This avoids implementing arbitrary queue removal.

| Event | Behavior |
|---|---|
| Invalid query | Return 422; do not enqueue |
| Queue full | Return 503 `queue_full`; do not retry |
| Disconnect observed while queued | Mark cancellation; emit `cancelled_before_search`; dispatcher later skips it |
| Disconnect observed after dispatch | Mark client cancellation; allow search to finish and record its outcome |
| Search exception | Emit `search_error`; return 500 if connected; continue with the next task |
| Successful search after disconnect | Emit `completed`; include its latency in the control window |

A client timeout does not guarantee immediate disconnect notification. Never infer cancellation from elapsed time alone. The service does not interrupt native search.

### Timing boundaries

Use `time.perf_counter_ns()` throughout the process. Persist offsets from a service-start origin, not raw clock values.

| Timestamp | Boundary |
|---|---|
| `received_ns` | Search handler entry, before body parsing |
| `enqueued_ns` | Successful FIFO insertion |
| `dispatched_ns` | Policy snapshot and executor submission |
| `search_started_ns` | Entry into the thread's timed search call |
| `search_finished_ns` | Search call returns or raises |
| `observation_added_ns` | Successful-search observation becomes visible to the controller |
| `terminal_ns` | Event-loop finalization of execution outcome |

`queue_ms = (search_started_ns - enqueued_ns) / 1e6`.

`search_ms = (search_finished_ns - search_started_ns) / 1e6`.

`service_ms = queue_ms + search_ms`.

Body parsing, query preparation, result serialization, and HTTP transmission are outside `service_ms`. Missing stages have null timestamps and durations. Failed searches can have measured durations but are excluded from the control window.

## 4. Feedback control

The controller periodically asks: **can we spend more search effort, or should we reduce it to relieve queueing?** It uses recent service latency (queue + search), not recall or client latency. Allowed probe settings come from offline recall calibration.

### Inputs and state

Controller fields are under `controller` in the configuration; `initial_nprobe` is a service-level field.

| Configuration | Meaning |
|---|---|
| `candidate_nprobes` | Increasing list of allowed settings; move only between adjacent entries |
| `initial_nprobe` | Starting setting; must appear in candidate_nprobes |
| `window_s` | How far back to look for completed searches |
| `interval_s` | How often to make a decision |
| `min_samples` | Minimum observations needed to act |
| `lower_ms`, `upper_ms` | Hold within this service-latency range; lower_ms < upper_ms |
| `cooldown_s` | Minimum time between actual setting changes |

State: `current_nprobe = initial_nprobe`, `last_change_ns = null`, `policy_version = 1`. These fields live on `ServiceRuntime`. Fixed mode never changes the setting and has no controller timer. Health mode replaces `lower_ms`/`upper_ms` with `lower_health`/`upper_health`. The numbers in the worked example below illustrate this loop. Checked-in development configs use the generated values in [health and control](health-and-control.md).

### How the loop works

1. **Collect:** after each successful search, append its finish time, service latency, and applied nprobe to the observation window. This does not trigger a decision.
2. **Select:** every `interval_s`, select observations completed in `(now - window_s, now]` and already available on the event loop. For example, a four-second window at second 10 covers completions after second 6 through second 10; at second 11, it covers seconds 7–11.
3. **Summarize:** sort service latencies and take position `ceil(0.95 * sample_count)` (one-based) as p95; an empty window has null p95.
4. **Decide:** apply the rules below in order. Insufficient samples and cooldown take priority over latency thresholds.
5. **Apply:** update the setting for later dispatches; never change an in-flight query. Log every decision, including holds.

```text
every interval_s:
    samples = successful observations completed within window_s
    p95_ms = nearest_rank_p95(samples.service_ms)
    next_nprobe = current_nprobe

    if sample_count < min_samples:
        hold: insufficient_samples
    elif last change was less than cooldown_s ago:
        hold: cooldown
    elif p95_ms > upper_ms:
        descend one candidate step, or hold: at_floor
    elif p95_ms < lower_ms:
        ascend one candidate step, or hold: at_ceiling
    else:
        hold: deadband

    if next_nprobe != current_nprobe:
        update current_nprobe and last_change_ns
    record window, sample_count, p95_ms, old/new setting, reason
```

The hold range prevents small threshold fluctuations from repeatedly reversing the setting. Cooldown gives the previous change time to affect requests, but can also delay a needed response.

**Exact rules**

- Threshold equality holds; cooldown expires at equality. Only an actual change restarts cooldown.
- Keep full request latency even if enqueue occurred before the window. Do not clear the window after a change or filter by nprobe.
- Start ticks `interval_s` after readiness. A delayed tick uses actual time and skips missed ticks; no catch-up adjustments.
- Include successful native searches even after client disconnect. Exclude failed searches, rejections, and unfinished tasks; record them separately.

### Worked example — hypothetical, not default settings

Assume calibration finds mean recalls of 84%, 91%, 96%, and 98% at nprobe 4, 8, 16, and 32. With a chosen 90% quality floor, use `candidate_nprobes=[8,16,32]`.

For illustration, set `initial_nprobe=16`, `window_s=4`, `interval_s=1`, `min_samples=100`, `cooldown_s=4`, `lower_ms=20`, and `upper_ms=40`.

| Tick | Samples in last 4s | Assumed p95 | Setting | Explanation |
|---|---:|---:|---|---|
| 1s | 60 | 15ms | 16 → 16 | Too few samples |
| 2s | 120 | 15ms | 16 → 32 | Spare latency budget; increase search effort |
| 3s | 180 | 45ms | 32 → 32 | Load rose, but cooldown still applies |
| 6s | 250 | 60ms | 32 → 16 | Cooldown expired; reduce search effort |
| 10s | 400 | 48ms | 16 → 8 | Latency remains high; reduce again |
| 14s | 480 | 30ms | 8 → 8 | Within the hold range |
| 18s | 240 | 15ms | 8 → 16 | Load recovered; restore search effort |
| 22s | 240 | 18ms | 16 → 32 | More headroom remains |

Assume load increases after 2s and falls after 14s. Omitted ticks are cooldown holds, except 15–17s, where p95 remains in the hold range.

At 6s, the window contains completions in `(2s,6s]`. One request enqueued at 5.940s, started at 5.985s, and finished at 6.000s: 45ms queueing + 15ms search = 60ms service latency. It is one of 250 samples; p95 is the 238th sorted latency, not necessarily this request's value. The next dispatch uses nprobe 16, but existing queueing does not disappear immediately.

**Limits and calibration**

- The window mixes old/new settings and historical queueing. Unfinished requests remain invisible; at the lowest candidate, overload may persist.
- Offline experiments determine candidate quality and search-cost differences. Service experiments determine load ranges, thresholds, timing parameters, and initial setting.
- Server thresholds are not client deadlines. Freeze calibrated values before final evaluation; the example values above are not performance claims.

## 5. Implementation layout and dependencies

Package structure:

```text
src/vdb/
  search_core/
    index.py          # IndexManifest, SearchCore, load_index, search
    preprocessing.py  # prepare_vectors, shared by index build and queries
  metrics.py          # nearest_rank, recall_at_10
  service/
    config.py      # Validated configuration
    models.py      # RequestContext, SearchTask, WorkerOutcome, Reply
    main.py        # CLI, composition, process lifecycle
    api.py         # HTTP handlers and disconnect observation
    execution.py   # FIFO, dispatcher, task finalization, one-second sampler
    control.py     # validate_selection, evaluate, run_controller
    status.py      # StatusWindow and the /status snapshot
    health.py      # weighted-pressure-v1 score
    telemetry.py   # Bounded writer thread
```

Dependencies: Python, NumPy, CPU FAISS, FastAPI/Starlette, Uvicorn, and YAML parsing; pin versions after a compatibility smoke test. Use async routes, one Uvicorn worker, and no reload. No runtime dependency on runner or dataset loaders.

## 6. Input artifacts and configuration

### Index artifact contract

Require a FAISS index file plus a JSON manifest. The offline subsystem must produce this contract; existing raw datasets are not service-ready indexes.

| Field | Type / rule |
|---|---|
| `schema_version` | Integer, 1 |
| `index_id` | Nonempty stable artifact identifier |
| `index_sha256` | SHA-256 of the serialized index |
| `index_type` | `ivf_flat` |
| `dimension`, `vector_count`, `nlist` | Positive integers; vector_count ≥10 |
| `metric` | `l2` or `inner_product` |
| `normalization` | `none` or `l2_unit` |
| `id_mapping` | `base_row_zero_based` for version 1 |
| `dataset_id` | Dataset artifact identifier |

Validate the manifest against the loaded index before readiness. Version 1 accepts only CPU IVF-Flat with a matching flat coarse quantizer and zero-based row IDs; reject wrappers and alternate mappings. Offline preparation defines metric and normalization; never infer them from a dataset name. Cosine-style search requires unit-normalized base/query vectors and inner product. Offline verification treats CUHK Deep1M as L2 with no normalization.

### Service configuration

Paths are resolved relative to the YAML file. Reject unknown keys. All calibrated fields below are required when applicable; do not silently substitute Handbook examples.

| Field | Validation / default |
|---|---|
| `node_id` | Required string, 1–128 characters |
| `index.path`, `index.manifest_path` | Existing readable files |
| `http.host`, `http.port` | Defaults `127.0.0.1`, `8000` |
| `mode` | Required: `fixed` or `adaptive` |
| `initial_nprobe` | Required integer in [1,nlist]; fixed mode uses it throughout |
| `queue_capacity` | Required positive integer |
| `faiss_threads` | Required positive integer |
| `blas_threads` | Required positive integer |
| `status_window_s` | Finite >0; default 10. Fixed mode uses it for the status window. Adaptive mode uses `controller.window_s` for that window. |
| `selection_path` | Required in adaptive mode. Optional in fixed mode. Startup verifies the selection checksum, index/dataset identity, recall floor, and configured candidates. |
| `health` | Required when `controller.algorithm` is `health`. `budget_ms` > 0. Weights are nonnegative and must sum to 1. |
| `controller.algorithm` | Adaptive only: `latency` or `health` |
| `controller.candidate_nprobes` | Adaptive only; sorted unique nonempty integers in [1,nlist], containing initial_nprobe |
| `controller.window_s`, `interval_s` | Adaptive only; finite >0 |
| `controller.min_samples` | Adaptive only; integer ≥1 |
| `controller.lower_ms`, `upper_ms` | Latency algorithm only; finite, 0≤lower_ms<upper_ms. Rejected on a health controller. |
| `controller.lower_health`, `upper_health` | Health algorithm only; finite, 0≤lower_health<upper_health≤100. Rejected on a latency controller. |
| `controller.cooldown_s` | Adaptive only; finite ≥0 |
| `output_root` | Writable parent; create a new service-run directory, never overwrite |
| `telemetry.buffer_records` | Positive integer; operational default 10000 |
| `telemetry.batch_records` | Positive integer ≤buffer_records; default 256 |
| `telemetry.flush_interval_s` | Finite >0; default 0.5 |
| `shutdown_grace_s` | Finite >0; operational default 30 |

Fixed mode omits controller parameters. Save all resolved defaults; telemetry/shutdown defaults are operational, not experimental targets.

CLI: `python -m vdb.service.main --config PATH`. Set native thread environment before numerical imports and FAISS OpenMP settings inside the search thread. Record requested/runtime thread settings; they do not reserve CPU cores.

## 7. HTTP contract

### POST /search

Content type: JSON. Body has exactly two fields:

| Field | Rule |
|---|---|
| `request_id` | String, 1–128 characters; caller supplies a unique value per invocation |
| `vector` | One-dimensional JSON numeric array of exactly manifest.dimension values; reject booleans, strings, NaN, infinity, and float32 overflow |

k is always 10. Reject additional fields such as client-supplied `nprobe` or `k`. Malformed JSON returns 422 `invalid_query`; unsupported content type returns 415 `unsupported_media_type`. Apply these responses through the same terminal-record path.

Success, HTTP 200:

| Field | Type / semantics |
|---|---|
| `service_run_id`, `request_id` | Strings |
| `ids` | Ordered integer array, length 0–10 |
| `distances` | Equal-length finite numeric array |
| `nprobe` | Actual applied integer |
| `timing_ms` | Object with `queue`, `search`, `service`, all finite nonnegative numbers |

Partial results: remove `-1` IDs and paired distances; preserve order, with no padding/retry or nprobe change. Return 200 and record result_count; Recall@10 still uses denominator 10. Out-of-range/duplicate IDs or nonfinite valid-ID scores return 500 `invalid_search_result`.

For L2, distances are FAISS squared L2 distances in ascending order. For inner product, the field retains its name but contains similarity scores in descending order. Do not convert scores into benchmark-specific angular distances. The manifest defines interpretation.

Error envelope:

```json
{
  "service_run_id": "<generated ID>",
  "request_id": "<valid supplied ID, or null>",
  "error": {"code": "queue_full", "message": "Search queue is full."}
}
```

| HTTP | Codes |
|---|---|
| 422 | `invalid_query` |
| 415 | `unsupported_media_type` |
| 503 | `queue_full`, `not_ready`, `stopping`, `observation_failed` |
| 500 | `search_failed`, `invalid_search_result` |

No automatic retry, caching, or deduplication. Invalid/reused request IDs do not identify the internal task; `observation_id` does. Do not expose exception tracebacks in HTTP responses.

### GET /health

Return ready, node_id, service_run_id, index_id, mode, current_nprobe, and nullable reason. Use 200 when ready, otherwise 503; queue fullness alone does not affect readiness. No state mutation or search telemetry. Before the port opens, connection refusal also means not ready.

`GET /config` and `GET /status` are implemented. Their fields, and the `node_id` and `policy_version` fields added to search responses, are specified in [search-node API](search-node-api.md).

## 8. Module contracts

- Interfaces below define behavior, not required syntax.
- Use integer monotonic nanoseconds and an injectable `now_ns()`.
- Event-loop ownership and cross-thread restrictions follow Section 2.

### 8.1 Search core — `search_core/index.py`

**Scope:** shared index loading, query preparation, and synchronous search. Owns the immutable index and manifest; has no HTTP, timing, or control dependencies.

| Interface | Contract |
|---|---|
| `load_index(path, manifest_path) -> SearchCore` | Validate artifacts; load CPU index; fail before readiness |
| `prepare_query(values) -> ndarray[float32, (1,d)]` | Validate, convert, normalize as declared; reject zero norm for unit normalization |
| `search(prepared_query, *, k, nprobe) -> CoreResult` | Check bounds; use per-call IVF parameters; validate/filter output as in Section 7 |

- `CoreResult`: ids, distances, result_count.
- Both offline and online callers use prepare_query; no duplicate normalization in the API.
- Require and smoke-test `SearchParametersIVF(nprobe=...)`; fail if unsupported, with no shared-index mutation fallback.

### 8.2 Models — `service/models.py`

| Type | Fields |
|---|---|
| `RequestContext` | observation_id, nullable request_id, phase timestamps, nprobe_used, policy_version_used, queue_depth_after_enqueue, client_cancelled, cancellation_reason, finalized |
| `SearchTask` | context, prepared_query, result_future, state. State starts as `queued`. Applied nprobe is stored on the context, not on the task. |
| `WorkerOutcome` | result, error_code, search_started_ns, search_finished_ns |
| Status window sample | Not a class. `StatusWindow` stores `(finished_ns, queue_ms, search_ms)` plus separate terminal outcomes. |
| Decision record | Dict returned by `evaluate`, not a class. `run_controller` adds `scheduled_ns`. Fields include decision_ns, window bounds, samples, nullable p95_ms, health_score, algorithm, old/new_nprobe, reason, cooldown_remaining_s, overload_at_floor. |
| `ServiceRuntime` | config, metadata, run ID/clock origin, readiness, execution engine, policy, window, telemetry, counters |

| State transition | Trigger |
|---|---|
| No task → rejected record | Admission failure; no SearchTask created |
| queued → dispatched | Native work submitted |
| queued → cancelled_before_search | Cancellation before dispatch |
| dispatched → completed / search_error | Valid result / execution failure |

- Terminal execution state is immutable.
- result_future is event-loop owned and distinct from the executor future. Resolve to success/error outcome values to avoid unobserved exception futures after disconnect.

### 8.3 Execution — `service/execution.py`

**Scope:** bounded FIFO, one-thread executor, admission, dispatch, cancellation, timing, and finalization.

| Interface | Contract |
|---|---|
| `try_submit(context, prepared_query) -> SearchTask or Reply` | Check accepting; put_nowait; record enqueue time/depth and counters without await. A `Reply` is an admission rejection. |
| `dispatch_loop() -> awaitable` | Sole consumer; skip canceled entries; snapshot policy; submit, await, and finalize one search at a time |
| `cancel_client(task, reason)` | Mark cancellation; finalize queued task; never cancel native work |
| `finalize(context/task, outcome)` | Guard exactly once; update counters, emit terminal record, resolve result future |
| `stop_accepting(reason)` | Disable admission |
| `stop()` | Stop admission, then wait on `queue.join()` until `shutdown_grace_s` |

- Call task_done once per dequeued entry; finalization does not remove queued entries.
- Dispatcher alone finalizes dispatched tasks, even after HTTP handler exit.
- Successful completion: add observation → finalize → resolve future, with no intervening await. Record finish time and observation_added_ns for replay.
- Handler cancellation must not cancel dispatcher/executor work.
- Search exception fails one request; unexpected dispatcher termination is fatal to the service.

### 8.4 HTTP — `service/api.py`

**Entry point:** `create_app(runtime) -> FastAPI`; register async routes and uniform error handlers from Section 7.

| Step | Action |
|---|---|
| Parse | Create RequestContext before reading body; prepare query through SearchCore |
| Admit | Delegate to ExecutionEngine |
| Wait | After body consumption, race protected result future against one disconnect watcher |
| Return | On result, stop/await watcher and format response |
| Cancel | On disconnect or handler cancellation, call cancel_client |

- Disconnect watcher is the sole subsequent ASGI receive consumer; wait for `http.disconnect`, with no competing readers. Shield the shared result future from route cancellation.
- Retain cancellation observed before finalization; never rewrite terminal records for later disconnects.
- Malformed input: finalize rejected context. Disconnect during body reading: rejected with internal code `client_disconnected`, client_cancelled=true, http_status=null.
- Execution finalization precedes serialization. Logged HTTP status means intended response, not confirmed delivery; cancellation before search has null status.

### 8.5 Control — `service/control.py`

**Scope:** event-loop-owned policy, completion-ordered observation deque, and the Section 4 algorithm.

| Interface | Contract |
|---|---|
| `validate_selection(config, manifest)` | Check `selection.json` against its stage checksum, index/dataset identity, recall floor, and configured candidates |
| `StatusWindow` in `status.py` | `add` records a successful search. `add_outcome` records an eligible terminal outcome. `snapshot(now)` prunes to `(now-window, now]`. |
| `evaluate(config, status, current, last_change_ns, now_ns)` | Pure function; returns a decision dict; no IO or mutation |
| `run_controller(runtime) -> awaitable` | Tick, snapshot, evaluate, apply an actual change, emit `control`; adaptive only |

`current_nprobe` and `policy_version` live on `ServiceRuntime`. `policy_version` increments only when nprobe changes.

- No hidden sample-count cap or nprobe filtering.
- Prune on insertion and snapshots; fixed mode also prunes during state sampling.
- No cross-thread locks required for event-loop-owned state.

### 8.6 Telemetry — `service/telemetry.py`

**Scope:** event-loop producers, bounded thread-safe queue, one writer thread, and Section 9 schemas.

| Interface | Contract |
|---|---|
| `start(manifest)` | Create fresh files and start writer before readiness |
| `emit(kind, record)` | Assign event_seq; nonblocking put_nowait of immutable snapshot |
| `close(final_manifest) -> awaitable` | Stop the writer, drain, flush/close, and write the final manifest |
| `fail(reason)` | Latch once; the runtime callback stops admission |

- The one-second state sampler is `ServiceRuntime._sample`. It calls `telemetry.emit("state", snapshot)`.
- Batch on record count or flush interval, whichever comes first. Writer owns JSON encoding/file IO; no per-record fsync or request/decision sampling.
- Overflow is detected by emit; writer IO failure reaches the event loop through a thread-safe callback.
- On either failure, stop admission and mark incomplete where possible. Do not report the failure through the broken log buffer.

## 9. Observation file schemas

Every JSONL record has `schema_version=1`, `service_run_id`, and process-wide increasing `event_seq`. Time fields ending `_ns` are service-relative offsets; durations ending `_ms` are milliseconds. Null means the event did not occur or was not observed, never zero. Emit finite JSON numbers only.

| File | Granularity | Fields |
|---|---|---|
| `manifest.json` | Startup; atomically updated at shutdown | Run ID, UTC start/end, status, failure reason, resolved config, index metadata/checksum, software/hardware/thread information, source revision/dirty flag, final counters, observation completeness |
| `requests.jsonl` | One terminal row per search invocation | observation_id, nullable request_id, all Section 3 timestamps, queue_ms/search_ms/service_ms, nprobe_used, result_count, queue_depth_after_enqueue, state, error_code, intended http_status, client_cancelled, cancellation_reason |
| `control.jsonl` | Every adaptive decision, including hold | scheduled_ns, decision_ns, window bounds, samples, p95_ms, health_score, health_components, algorithm, old/new_nprobe, policy_version, reason, cooldown_remaining_s, overload_at_floor, accepting |
| `state.jsonl` | Every second, plus startup/shutdown | sampled_ns, queue_depth, worker_busy, current_nprobe, cumulative counters below |

**Record semantics**

- Manifest status: starting/running/complete/failed. A crash may leave running; only complete establishes a fully written run. Unavailable platform/revision fields are null.
- Request timestamps use Section 3 boundaries. Unreached stages are null; do not store vectors or neighbor arrays. Crashes may leave missing terminal rows; do not manufacture results.
- Control reasons: insufficient_samples, cooldown, down, up, at_floor, at_ceiling, deadband. Health mode also uses errors_present. window_end_ns=decision_ns. Fixed mode leaves control.jsonl empty.
- Queue depth includes canceled entries awaiting dequeue; worker_busy spans dispatch through result collection. Sampling can miss instantaneous peaks.

| Counter | Increment when |
|---|---|
| received | Search handler entered |
| admitted | Successfully enqueued |
| rejected | Rejected before admission; also count by error_code |
| completed | Search and result validation succeeded |
| search_errors | Dispatched search failed |
| cancelled_before_search | Admitted task canceled before dispatch |
| client_cancellations_observed | Cancellation observed before finalization, independently of execution outcome |

After all handlers and tasks settle: `received = admitted + rejected` and `admitted = completed + search_errors + cancelled_before_search`.

## 10. Process lifecycle

Experimental phases and restart policy belong to the runner; the service only manages process resources.

| Phase | Required actions |
|---|---|
| Configure | Read YAML; set native thread environment before numerical imports |
| Initialize | Generate run ID and clock origin; load/validate index; initialize the persistent search thread and components |
| Ready | Accept requests only when index, dispatcher, and telemetry are healthy; startup failure exits nonzero |
| Stop admission | On SIGINT/SIGTERM or fatal background failure, mark stopping and stop accepting connections |
| Drain | Keep dispatcher, controller, and writer alive while existing handlers/tasks settle, within shutdown_grace_s |
| Close | Stop timers; write final counters; close executor; flush logs; mark complete |

- Mark stopping before Uvicorn waits for active handlers, not only during ASGI lifespan teardown.
- At shutdown deadline: cancel queued tasks with reason `shutdown`, mark run incomplete, and persist outstanding identifiers where possible.
- An in-flight native call cannot be safely killed as a Python thread. If it hangs, the external runner/supervisor must terminate the process; never claim a complete shutdown. Failures exit nonzero when exit is possible.
- No warm-up flag, experiment reset, automatic restart, or service-side client deadline.
