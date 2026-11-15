# COEN6317 — Cloud Vector Databases for AI

Distributed vector-search course project. The first implementation provides a
reusable CPU FAISS IVF-Flat search core and a fixed-mode FastAPI search node.
The proxy, offline dataset pipeline, adaptive controller and composite health
score remain separate follow-up work.

## Run the first search node

Tested with Python 3.12 on Windows. Commands below run from the repository root.
The lock file records the tested runtime and test dependencies. On Linux/macOS,
use `.venv/bin/python` instead of `.venv/Scripts/python`.

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.lock
.venv/Scripts/python -m pip install -e . --no-deps
.venv/Scripts/python scripts/make_demo_index.py --output assets/demo
.venv/Scripts/python -m vdb.service.main --config configs/service-fixed.example.yaml
```

The demo creates 512 synthetic 16-dimensional vectors; it is an integration
fixture, not an additional benchmark dataset. It refuses to overwrite existing
artifacts. The service loads the saved index at startup and listens on port 8000.

In a second terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/search -ContentType application/json -InFile assets/demo/query.json
Invoke-RestMethod http://127.0.0.1:8000/status
```

Stop with Ctrl+C. Each service run writes a fresh directory under `runs/` with
`manifest.json`, `requests.jsonl`, `state.jsonl`, and an empty `control.jsonl`
in fixed mode. A complete run is marked only after draining work and closing logs.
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
- `/health` reports readiness; `/status` exposes raw load signals. Queue fullness
  alone does not make the node unready. No composite score is claimed yet.
- `nprobe` is selected by the node at dispatch. Clients cannot override it.
- The core has no dependency on the proxy, Redis, dataset loaders or workload runner.

See [search-node API](docs/design/search-node-api.md) and
[distributed integration](docs/design/distributed-integration.md).

## Benchmark artifacts

Use exactly SIFT1M, Deep1M and GloVe-100 for final evaluation. The raw files listed
in `docs/datasets.md` are not included in Git. Replace demo paths with an offline
IVF-Flat index and its manifest. Do not infer dimensions or preprocessing from a
dataset name. Calibration must establish admissible search settings and the recall
floor; this implementation does not establish any benchmark accuracy or SLO result.

Adaptive mode is intentionally rejected by the first implementation. The
latency-only controller in the design is a baseline for later work; health-based
control, Redis publishing, routing and final experimental targets are not implemented.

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
