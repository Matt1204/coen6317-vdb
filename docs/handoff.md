# Search-node handoff

This branch supplies the reusable vector-search core and web service. It searches
precomputed vectors; it does not train an embedding model or convert text/images
into embeddings. The teammate can build the proxy against the existing API.

## Delivered components

- `src/vdb/search_core/`: validated IVF-Flat loading, shared preprocessing,
  request-scoped nprobe and top-10 search, independent of HTTP and routing.
- `src/vdb/offline/`: prepare, build, calibrate and select stages for exactly
  SIFT1M, CUHK Deep1M 256D and GloVe-100. Stages preserve identities, checksums,
  query splits and complete raw calibration measurements.
- `src/vdb/service/`: bounded FIFO admission, persistent FAISS worker, fixed or
  adaptive search, versioned health score, structured errors, request/control
  telemetry, readiness and graceful shutdown.
- `configs/`: per-dataset offline configuration and measured fixed/latency/health
  service configurations. The 90% mean calibration Recall@10 floor is enforced
  through the selection artifact. Budgets and controller thresholds are development
  starting values, to be frozen after service profiling.
- `scripts/check_sift1m_service.py`: despite its historical name, supports all
  three profiles; compares real HTTP responses with the shared offline core and
  checks persisted logs after shutdown.
- `scripts/profile_node.py`: single-node development traffic driver with planned
  arrivals, scheduler-lag reporting and explicit failure accounting. It is not
  the final distributed experiment runner.

## Run and integrate

Install the locked dependencies and editable package using README. For a fast
API-only start, use the synthetic demo there. For real data, use the preparation
instructions in [dataset setup](dataset-setup.md), then run all four offline
stages in order: `prepare`, `build`, `calibrate`, `select`.

Each stage refuses to overwrite its output. To recalibrate, copy the offline YAML
and choose fresh calibration/selection paths. Generate matching service YAMLs:

```powershell
.venv/Scripts/python scripts/generate_service_configs.py --config configs/offline-sift1m.yaml --output-dir configs/local
.venv/Scripts/python -m vdb.service.main --config configs/local/service-sift1m-health.yaml
```

For multiple replicas, copy the same index and selection artifacts and assign a
different `node_id` and port to each process. Do not rebuild one index per replica.
Run one Uvicorn worker per node, without reload. YAML paths are relative to the
YAML file. Defaults bind to loopback; choose a reachable interface for remote
nodes on the team's trusted experiment network.

The minimal serving artifact bundle includes the entire `index/` directory, the
selection directory referenced by `selection_path`, and the matching service YAML.
Preserve `stage.json` beside `selection.json`: startup verifies the selection checksum.
Keep the full prepared/calibration stages and original acquisition reports for
reproduction and evaluation. Large data, indexes and runs are gitignored and
must be transferred separately or regenerated; pulling this branch does not
download them. Do not silently reuse a selection with a different index.

## API boundary

| Endpoint | Proxy use |
|---|---|
| `GET /health` | Readiness and process incarnation (`service_run_id`). |
| `GET /config` | Confirm identical index identity, dimension, metric, preprocessing and candidates across replicas. |
| `GET /status` | Load/health snapshot, sequence, queue state and local policy; track freshness using the proxy's own clock. |
| `POST /search` | Forward `request_id` and numeric `vector`; receive top-10 IDs/distances, applied nprobe, policy version and timing. |

Full schemas and error semantics: [search-node API](design/search-node-api.md).
The node owns nprobe at dispatch; the proxy owns node selection. A full queue
returns 503; a timeout does not prove a native search stopped. Retries and duplicate
execution accounting are proxy responsibilities. Never compare absolute monotonic
timestamps from different processes.

## Health and control parameters

The versioned score is `100 * (1 - (0.30 Q + 0.25 L + 0.20 A + 0.15 D + 0.10 E))`:
queue occupancy, normalized successful p95 service latency, normalized oldest
waiting/active age, late-success fraction and failure fraction. All normalized
components are clipped to [0,1]; unready nodes score zero. Raw components and
sample counts remain visible. See [precise definitions](design/health-and-control.md).

The control knob is **nprobe**, bounded by the measured per-dataset candidates.
Generated settings use a 2-second window, 0.5-second update interval, 20 minimum
samples and 1-second cooldown. The health deadband is [70,90]; latency control
uses [B/2,B], where B initially equals max(10ms, four times isolated p95 at the
lowest passing nprobe). Controllers move one candidate at a time. At the floor,
overload is reported; accuracy limits are not relaxed. These are development
parameters, not a validated end-to-end SLO or an optimal controller.

## Verification and remaining integration work

The checked-in [validation report](validation/search-node-handoff.md) records the
completed measurements and checks, with their limitations. Calibration uses only
the saved calibration split; evaluation queries remain held out. A 90% calibration
average is not a per-query or future-workload guarantee.

The teammate's next work is the proxy, status freshness/availability handling,
routing baselines, optional Redis transport, and the distributed experiment runner.
The team must then freeze development parameters and evaluate all three datasets
on held-out queries with identical resources and arrivals, counting every failed,
late and rejected request. Compare fixed effort, local adaptation, health routing
and their combination. Record commit/configuration identities and generator lag.
The current local traffic checks do not establish capacity, SLO success or a
performance advantage.
