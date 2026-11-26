# COEN 6317 · Cloud Vector Databases for AI

This course project serves vector searches from FAISS IVF-Flat replicas behind
an HTTP proxy. Each replica can adjust how many index lists it searches
(`nprobe`) using recent latency or its health score. Offline preparation and
calibration support SIFT1M, Deep1M, and GloVe-100.

## Quick start

Use Python 3.12 and run from the repository root. On Windows, use
`py -3.12` to create the environment and `.venv/Scripts/python` thereafter.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install -e . --no-deps
.venv/bin/python scripts/make_demo_index.py --output assets/demo
.venv/bin/python -m vdb.service.main --config configs/service-local.example.yaml
```

The demo node listens at `127.0.0.1:8001`. Check `/health` or send
`assets/demo/query.json` to `POST /search`. Use the
[runbook](docs/runbook.md) for a three-node demo and Docker Compose.

## Experiments

The SIFT1M study covers Scale Out, Probe Shift, and Weak Node. The
[results](docs/validation/sift1m-formal-results.md) include the measured
outcomes and one command per scenario to reproduce them. Prepare the
dataset through `select` before running the scenarios.
[Dataset setup](docs/dataset-setup.md) · [Scenario files](configs/experiments/)
· [SIFT1M plan](docs/design/sift1m-experiment-plan.md)
· [GloVe-100 plan](docs/design/glove100-experiment-plan.md)
· [GloVe-100 results](docs/validation/glove100-formal-results.md)
· [Deep1M plan](docs/design/Deep1M-experiment-plan.md)
· [Deep1M results](docs/validation/deep1m-formal-results.md)

Prepared data and raw logs live under `assets/` and `runs/`. Open a local
run folder in the [log viewer](run-log-viewer.html) or [viewer v2](run-log-viewer-v2.html).

## Project map

| Area | Code | Documentation |
|---|---|---|
| Offline preparation and calibration | `src/vdb/offline/` | [Architecture and artifact formats](docs/design/offline-preparation-and-calibration.md) |
| Search core and node | `src/vdb/search_core/`, `src/vdb/service/` | [Node API](docs/design/search-node-api.md) · [Health and control](docs/design/health-and-control.md) |
| Routing proxy | `src/vdb/proxy/` | [Routing and proxy API](docs/design/distributed-routing.md) |
| Distributed experiments | `scripts/run_scenario.py`, `scripts/run_distributed_load.py` | [Runbook](docs/runbook.md#versioned-scenarios) |

[Project overview](docs/design/overview.md) · [Dataset and search-node handoff](docs/handoff.md)

## Checks

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m pip check
```
