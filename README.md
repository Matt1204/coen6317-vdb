# COEN6317 — Cloud Vector Databases for AI

Distributed vector-search course project. This branch provides the reusable CPU
FAISS IVF-Flat core, fixed/adaptive FastAPI search node, multi-metric health score,
and offline preparation/build/calibration/selection for SIFT1M, Deep1M and GloVe-100.
The proxy routes searches across replicas. Use the [runbook](docs/runbook.md)
to start the proxy and three nodes in Docker Compose or in terminal tabs and
try their HTTP APIs. The [handoff guide](docs/handoff.md) covers the search node
and dataset workflow.

## Run the first search node

Tested with Python 3.12 on Windows. Commands below run from the repository root.
The lock file records the tested runtime and test dependencies. On Linux/macOS,
use `.venv/bin/python` instead of `.venv/Scripts/python`.

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.lock
.venv/Scripts/python -m pip install -e . --no-deps
.venv/Scripts/python scripts/make_demo_index.py --output assets/demo
.venv/Scripts/python -m vdb.service.main --config configs/service-local.example.yaml
```

The demo creates 512 synthetic 16-dimensional vectors and measures the search
settings used by the adaptive template. For an existing demo index that needs a
selection, run the generator with `--selection-only --output assets/demo`. The
service loads the index and selection at startup and listens on port 8001.

In a second terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8001/search -ContentType application/json -InFile assets/demo/query.json
Invoke-RestMethod http://127.0.0.1:8001/status
```

Stop with Ctrl+C. Each service run writes a folder such as
`runs/node-1-Nov-20_18-05/` using its node ID and the Montreal local time
(month, day, hour, and minute).
It contains `manifest.json`, `requests.jsonl`, and `control.jsonl` (empty in fixed
mode). A run is marked complete after draining work and closing logs.
An interrupted or failed run must not be treated as a complete experiment.

## Test

```powershell
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m pip check
```

Tests cover exact-reference search, L2 and normalized inner product, artifact and
query validation, FIFO/overflow/cancellation, failure reporting, log persistence,
and two independent processes serving real HTTP requests on temporary local ports.
The current Starlette release emits a TestClient/HTTPX deprecation warning; it
does not affect the real-HTTP integration test.

## Integration boundary

- Your search node owns one index, bounded pending queue and persistent FAISS thread.
- The proxy chooses a node and forwards the existing request ID and vector.
- Run separate processes with distinct `node_id` values and ports. Do not enable
  multiple Uvicorn workers or reload inside one node.
- `/health` reports readiness; `/status` exposes raw load signals and the configured
  versioned health score. Queue fullness alone does not make the node unready.
- `nprobe` is selected by the node at dispatch. Clients cannot override it.
- The core has no dependency on the proxy, Redis, dataset loaders or workload runner.

See [search-node API](docs/design/search-node-api.md) and
[distributed integration](docs/design/distributed-integration.md). The exact health
formula, counting rules and policy safeguards are in [health and control](docs/design/health-and-control.md).

## Benchmark artifacts

Use exactly SIFT1M, Deep1M and GloVe-100 for final evaluation. The raw files listed
in `docs/datasets.md` are not included in Git. See [dataset setup](docs/dataset-setup.md)
for downloads, checksum validation, extraction and the real SIFT1M service workflow.
Do not infer dimensions or preprocessing from a dataset name. Calibration must
establish admissible search settings and the recall floor; the integration checks
do not establish a final benchmark result or SLO success.

## Real SIFT1M service

After the dataset audit in the setup guide:

```powershell
.venv/Scripts/python -m vdb.offline.main prepare --config configs/offline-sift1m.yaml
.venv/Scripts/python -m vdb.offline.main build --config configs/offline-sift1m.yaml
.venv/Scripts/python -m vdb.offline.main calibrate --config configs/offline-sift1m.yaml
.venv/Scripts/python -m vdb.offline.main select --config configs/offline-sift1m.yaml
.venv/Scripts/python -m vdb.service.main --config configs/service-sift1m-health.yaml
```

Preparation uses the full million-vector base, saves the 2,000/8,000 calibration/
evaluation split, and verifies 32 calibration queries with exact search. Building
trains 1024 clusters on 65,536 separate learning vectors, checks save/reload and
full-probe results, and publishes the service manifest only after passing checks.
All stages refuse to overwrite existing output directories. If artifacts already
exist, verify/reuse them or select new output directories in a copy of the config.

For an automated real-HTTP check (requires port 8000 to be free):

```powershell
.venv/Scripts/python scripts/check_sift1m_service.py --config configs/service-sift1m-health.yaml --prepared assets/derived/sift1m/prepared --output assets/derived/sift1m/http-check-adaptive.json
```

This starts and drains a temporary node, compares responses against the shared
offline core, and verifies persisted request records. It refuses to overwrite the
report. Each applied nprobe must be in the measured selection. The historical
`service-sift1m.yaml`/nprobe=8 integration example is not a qualified setting;
use the new fixed/latency/health configs bound to the selected candidates.
See [initial validation](docs/validation/sift1m-service-check.md) for historical
results, and the handoff guide for current calibration and validation evidence.

For Deep1M or GloVe-100, use `offline-deep1m.yaml` or `offline-glove100.yaml` with
the same four commands. Selection uses the user-approved 0.90 mean calibration
Recall@10 floor. Generated service configurations enforce the index-bound
selection, but their budgets/health weights remain development parameters.
To generate fresh configurations after a new calibration, run:

```powershell
.venv/Scripts/python scripts/generate_service_configs.py --config configs/offline-sift1m.yaml --output-dir configs/local
```

Run datasets one at a time for comparable timings. Calibration records every
query/probe/round, uses a persistent search thread and keeps evaluation queries
held out.

## Project design

- [Project overview](docs/design/overview.md): start here for the project background, architecture, and plan.
- [Offline preparation and calibration](docs/design/offline-preparation-and-calibration.md): data checks, index building, and `nprobe` calibration.
- [Online search service](docs/design/online-search-service.md): HTTP API, query execution, search controller, and logging.

The "experiment runner and analysis" design is still pending. The older proposal
source and PDF in `docs/proposal-report/` describe the pre-feedback single-machine
proposal; they have not been silently rewritten as the updated submitted document.

## Collaboration

1. Pull the latest from `main`
2. Create your branch like `first_name/project-proposal`.
3. Open a pull request.
