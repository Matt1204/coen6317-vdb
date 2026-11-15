# Distributed integration handoff

The updated proposal uses a fixed pool of search nodes behind a proxy. The first
implementation provides the reusable core, fixed/adaptive node and health metric. It deliberately
leaves the proxy and routing policy to their owner.

## Start two replicas

Create the synthetic demo as documented in README. Copy the example configuration
to two YAML files in `configs/`; give them distinct `node_id` values and ports
(for example node-1:8000, node-2:8001). Keep their index paths identical. Run the
service CLI once per configuration in separate terminals. Each process generates
a fresh service_run_id and separate output directory. Tests also exercise this
arrangement over real HTTP with two processes.

## Proxy contract

1. Check `/config` and `/health`. Route within a pool sharing the same index_id,
   metric, normalization and dimension. A restart changes service_run_id.
2. Poll `/status`; retain raw fields, sequence, process incarnation and local
   monotonic receipt time. Compare elapsed freshness locally, not monotonic clocks
   from different processes. Discard older snapshots within an incarnation.
3. Exclude unavailable or stale nodes. Poll interval and expiry are experimental
   parameters to choose during profiling, not hard-coded research claims.
4. Preserve request_id and vector. Record target node, attempt identity, proxy
   queue/transport time, status snapshot used and outcome. Any retry policy belongs
   to the proxy and must account for duplicate executions in logs and evaluation.
5. Treat 503 queue_full as admission rejection. It does not mean the node crashed.
   Do not assume a client timeout stopped a native search.

Redis is optional transport for the same versioned snapshots. If adopted, the
adapter must expire stale records; loss of Redis must not alter core search logic.
An index should be replicated, not rebuilt separately for each comparison.

## Health and control integration

The node implements [weighted-pressure-v1 and local control](health-and-control.md).
It exposes both the score and its raw inputs. The selected settings meet the
user-approved 0.90 mean calibration Recall@10 floor. Local budgets and the five
weights are explicit development parameters; they are not a professor-approved
end-to-end deadline or a proven optimal health metric.

Keep status-blind and latency-only routing baselines. Compare fixed search effort,
local adaptation, health routing and their combination using identical index,
service count, resources, arrivals and query sequence. Keep all failed/late/rejected
requests in client accounting. Only the runner establishes end-to-end on-time
success and evaluation recall.

## Current limitations

- Redis and the proxy are not implemented here. The core, all three dataset
  adapters, offline stages, local controllers and score are provided for integration.
- Synthetic and real HTTP checks establish correctness/integration. Separate full
  calibration sweeps qualify candidates; neither establishes final distributed
  performance. See [current evidence](../validation/search-node-handoff.md).
- The CLI stops admission before Uvicorn waits for HTTP handlers. Uvicorn's HTTP
  grace and the runtime queue-drain grace are sequential phases; shutdown can take
  approximately twice shutdown_grace_s. The manifest marks a runtime drain timeout
  incomplete, records outstanding IDs, and the CLI exits nonzero. A Python thread
  cannot safely interrupt a hung FAISS call.
- Source revision/dirty metadata are currently null in run manifests; record the
  revision with experiment configuration until provenance capture is added.
- Readiness means index/worker/logging availability, not unlimited queue capacity.
