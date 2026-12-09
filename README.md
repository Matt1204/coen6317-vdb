# Health-Aware Routing and nprobe Control for Vector Search

COEN 6317 · Cloud Vector Databases for AI

This project studies how a vector search service handles changing query load
and slow search nodes. Each node holds a full copy of a FAISS IVF-Flat index
and publishes a health score based on its queue, latency, and errors. The
HTTP proxy can use that score to choose which node receives a query.

A node can also use its score to adjust `nprobe`, the number of index lists
it searches per query. Searching more lists generally takes longer and
improves recall. Offline calibration measures that trade-off and qualifies
values for the controller using a mean Recall@10 floor of 0.90.

![System architecture showing offline index preparation and calibration, the proxy, and the health score used for routing and nprobe control](docs/figures/system-architecture.png)

## Build and installation

Clone the repository and install the project with Python 3.12.

```bash
git clone https://github.com/Matt1204/coen6317-vdb.git
cd coen6317-vdb
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install -e . --no-deps
```

On native Windows, run the commands in Git Bash, use `py -3.12` to create the
environment, and replace `.venv/bin/python` with `.venv/Scripts/python`.
For the Docker and benchmark commands on Windows, set up the Python
environment in WSL2 using the commands above.

[requirements.lock](requirements.lock) pins the Python dependencies.
[pyproject.toml](pyproject.toml) declares the package and optional dependencies.
The [Docker setup](docs/runbook.md#docker-compose) uses the same lockfile.

## Running the system

Build a small synthetic index and start one search node in the Python
environment.

```bash
.venv/bin/python scripts/make_demo_index.py --output assets/demo
.venv/bin/python -m vdb.service.main --config configs/service-local.example.yaml
```

The first command creates `assets/demo/`. Reuse that directory on later
starts. From a second terminal at the repository root, check readiness and
send the generated query.

```bash
curl -fsS http://127.0.0.1:8001/health
curl -fsS http://127.0.0.1:8001/search \
  -H 'Content-Type: application/json' --data-binary @assets/demo/query.json
```

The health response shows `"ready": true`. The search returns HTTP 200 with ten
neighbor IDs, their distances, and the `nprobe` used. The first neighbor is
ID `0` because the demo queries a vector from the index. Press Ctrl+C in the
service terminal to stop.

To try routing, start the [proxy and three nodes with the same demo index](docs/runbook.md#three-node-demo).
To serve a benchmark index, follow the [Docker Compose instructions](docs/runbook.md#docker-compose).

## Reproducing the experiments

The evaluation uses SIFT1M, CUHK Deep1M, and GloVe-100. It measures delivery,
Recall@10, and tail latency while adding search nodes, slowing one node, and
changing the query rate. Follow [dataset preparation](docs/datasets.md) and
the [experiment guide](docs/experiments.md) for the commands and scenario files
for all three datasets. The scripts write new logs and metrics to `runs/`.
Downloaded data and indexes stay under `assets/`. Both directories are local.

## Repository map

| Component | Implementation | Reference |
|---|---|---|
| Index preparation and calibration | [`src/vdb/offline/`](src/vdb/offline/) | [Offline stages](docs/design/offline-preparation-and-calibration.md) |
| Search core and node | [`src/vdb/search_core/`](src/vdb/search_core/), [`src/vdb/service/`](src/vdb/service/) | [Node API](docs/design/search-node-api.md), [health and control](docs/design/health-and-control.md) |
| Routing proxy | [`src/vdb/proxy/`](src/vdb/proxy/) | [Routing policies and proxy API](docs/design/distributed-routing.md) |
| Experiment runner | [`scripts/run_scenario.py`](scripts/run_scenario.py), [`scripts/run_distributed_load.py`](scripts/run_distributed_load.py) | [Scenario files](configs/experiments/), [offline log viewer](viewer/run-log-viewer-v2.html) |
