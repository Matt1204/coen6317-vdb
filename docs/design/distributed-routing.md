# Distributed routing

One proxy forwards each search to a verified replica of the same FAISS index.
The [search-node API](search-node-api.md) defines the request and response body.
The [runbook](../runbook.md) covers native and Docker launches.
[Native proxy settings](../../configs/proxy-local.example.yaml) ·
[Compose proxy settings](../../deploy/proxy.local.yaml)

## Readiness and health

Each replica starts `unverified`. The proxy polls `/status` and verifies the
node ID, run ID, and expected index through `/config` before marking it `up`.
A restart requires verification of the new run ID. A node moves to `down`
when it reports itself unready, reaches the consecutive poll failure limit,
or refuses a current search connection. Node queue rejections and forwarding
timeouts leave readiness unchanged.

The proxy accepts health measurements from verified polls and matching
search reply headers (`X-Node-Health` and `X-Node-Health-Seq`). Only a
higher sequence for the verified node run updates the cached observation.
Repeated samples keep their original reception time. New runs reset the
sequence. Freshness uses the proxy's monotonic clock. [Health score](health-and-control.md#health-score-version-weighted-pressure-v1)

| Setting | Local default |
|---|---:|
| Status poll interval | 300 ms |
| Timeout per status or config request | 250 ms |
| Consecutive poll failures before marking a node down | 3 |
| Node health cache refresh | 100 ms |
| Health observation freshness | 500 ms |
| Health score deadband | 5 points |
| Search connection timeout / total upstream timeout | 100 ms / 300 ms |
| Connection / keep-alive limit | 34 / 34 per node |

## Routing policies

Eligible nodes are `up` and have a free upstream slot. A sole eligible node
receives the request. P2C (power of two choices) samples two distinct eligible
nodes with a seeded generator. A health preference requires two fresh scores
whose gap exceeds the deadband. Sampled order breaks remaining ties.

| Policy | Selection |
|---|---|
| `round_robin` | Cycle through eligible nodes in config order. |
| `p2c_inflight` | Choose the node with fewer requests in flight. |
| `health_p2c` | Choose fewer requests in flight, using health to break an exact tie. |
| `health_p2c_tolerant` | Use health when the in-flight counts differ by at most one, with fewer in flight as the fallback. |

The proxy selects a node and reserves its slot together on one event loop.
It releases the slot at the end of every request. The proxy makes at most one
upstream attempt per request.

## Forwarding and errors

`POST /search` accepts up to 1 MiB and forwards the request body to the chosen
node. The proxy reads `request_id` for logging. The node validates the vector.
A reply must carry the assigned `X-Node-Run-Id`. The proxy relays the status
and body of a verified reply, preserves content type and node health headers,
and adds `X-Proxy-Node`.

| HTTP status | Proxy error code | Condition |
|---|---|---|
| 413 | `request_too_large` | Request body exceeded 1 MiB. |
| 503 | `observation_failed` | The proxy stopped admitting work after a logging failure. |
| 503 | `no_available_node` | The pool has no verified `up` node. |
| 503 | `proxy_busy` | Up nodes have no free slot, or the upstream connection pool is full. |
| 504 | `upstream_timeout` | Forwarding exceeded its deadline. |
| 502 | `upstream_unreachable` | The connection to the node failed. |
| 502 | `upstream_failed` | Another upstream transport error occurred. |
| 502 | `upstream_run_mismatch` | The reply lacked the assigned node run ID. Polling re-verifies a still-current assignment. |

Proxy errors include `proxy_id`, `request_id` (or `null`), and `error.code` and
`error.message`. A disconnect cancels forwarding and logs `client_cancelled`.
Shutdown cancellation logs `shutdown_cancelled`. A FAISS query already running
may still finish after forwarding ends.

## Status API

- `GET /health` returns `ready`, `up_nodes`, `proxy_id`, and `proxy_run_id`.
  It returns HTTP 200 when the proxy can accept searches and has an up node,
  or HTTP 503 otherwise.
- `GET /status` returns HTTP 200 with the health fields plus
  `schema_version`, `policy`, `index_id`, `event_loop_lag_ms`, and the ordered
  `nodes` list. Each node includes its ID, URL, state and reason, last verified
  run ID, in-flight count, poll failures, and last accepted health observation
  with its sequence, source, and age.

## Logs

| File | Contents |
|---|---|
| `manifest.json` | Run ID, resolved settings, index ID, status, timestamps, and outcome counts. |
| `requests.jsonl` | Terminal outcomes, search IDs, routing candidate order and decision rule, the node view, assigned and replying run IDs, status codes, and timings. |
| `nodes.jsonl` | Node state and verification transitions. |

Each JSONL row carries the process run ID and an event sequence. Request rows
record body-read, routing, upstream, total, and proxy-overhead time, plus the
last event-loop lag sample. Durations use the proxy clock. Join runner,
proxy, and node events by request ID and the corresponding process run IDs.

A finalized `complete` manifest records one terminal outcome per request
received. An interrupted or failed writer leaves diagnostics in the manifest
or an incomplete run. Docker Compose allows the proxy and nodes time to
drain and flush logs. [Run folder layout and replay](../experiments.md#inspect-the-results)
