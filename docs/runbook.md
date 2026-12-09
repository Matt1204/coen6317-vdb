# Run the vector search system

Run commands from the repository root after
[installing the project](../README.md#build-and-installation). The proxy
forwards each query to one ready search node. Each node loads the same index.
For performance measurements with scheduled traffic, use the
[experiment guide](experiments.md).

## Three-node demo

Use the synthetic index from the [README](../README.md#running-the-system).
Stop the single-node demo first to free port 8001. Start one process per
terminal using the supplied demo configs.

```bash
# Terminal 1
.venv/bin/python -m vdb.service.main --config configs/service-local.example.yaml --node-id node-1 --port 8001

# Terminal 2
.venv/bin/python -m vdb.service.main --config configs/service-local.example.yaml --node-id node-2 --port 8002

# Terminal 3
.venv/bin/python -m vdb.service.main --config configs/service-local.example.yaml --node-id node-3 --port 8003

# Terminal 4
.venv/bin/python -m vdb.proxy.main --config configs/proxy-local.example.yaml \
  --index-manifest assets/demo/index-manifest.json
```

Check the proxy in a fifth terminal. Send the demo query when the status
shows `"up_nodes": 3`.

```bash
curl -fsS http://127.0.0.1:9000/status
curl -fsS -i http://127.0.0.1:9000/search \
  -H 'Content-Type: application/json' --data-binary @assets/demo/query.json
```

The response includes the top ten neighbors and the `X-Proxy-Node` header
that identifies the responding node. To try another routing policy, restart
the proxy with `--policy round_robin` or another
[supported policy](design/distributed-routing.md#routing-policies). Press
Ctrl+C in each service terminal to stop. The processes write logs under
`runs/`.

## Docker Compose

Start Docker Desktop or Docker Engine with the Compose plugin. On Windows,
use a Bash shell in WSL2 with Docker integration for the Docker commands.
Prepare your [benchmark dataset](datasets.md) through `select` and free ports
8001–8003 and 9000 by stopping any demo processes. Compose mounts the local
index and starts the proxy plus three nodes.

Create `deploy/.env` from the example on the first launch.

```bash
[ -f deploy/.env ] || cp deploy/.env.example deploy/.env
```

Set `DATASET` to `sift1m`, `deep1m`, or `glove100`. The example uses
fixed `nprobe` and health-aware routing. Set `MODE=latency` or `MODE=health`
to try an adaptive node config. `POLICY` selects the proxy's routing policy,
and `NODE_CPUS` sets the CPU quota per node.

Create the log directory for this launch, build the image, and start the
services.

```bash
.venv/bin/python scripts/prepare_run.py
docker compose --env-file deploy/.env -f deploy/compose.local.yaml config --quiet
docker compose --env-file deploy/.env -f deploy/compose.local.yaml up --build -d
```

While the nodes load their indexes, check the proxy until it shows
`"up_nodes": 3`.

```bash
curl -fsS http://127.0.0.1:9000/status
```

Send a small batch of held-out queries. Use the dataset selected in
`deploy/.env` for `--dataset`.

```bash
.venv/bin/python scripts/run_distributed_load.py \
  --scenario compose-check --dataset sift1m --count 50 --concurrency 4
```

The client prints the output directory and writes `summary.json` there with
the number of replies and mean Recall@10. Stop the services to flush their
logs.

```bash
docker compose --env-file deploy/.env -f deploy/compose.local.yaml down
```

## HTTP API and logs

The proxy listens at `http://127.0.0.1:9000`. Node ports are 8001–8003.

| Endpoint | Proxy | Search node |
|---|---|---|
| `GET /health` | Readiness and count of ready nodes | Readiness and current `nprobe` |
| `GET /status` | Active routing policy and node pool | Queue, health score, and recent activity |
| `GET /config` | | Loaded index and settings |
| `POST /search` | Forward a query to a ready node | Return nearest-neighbor IDs and distances |

Send JSON with a unique `request_id` and a numeric `vector` whose length
matches the index. The demo uses 16 dimensions, SIFT1M 128, Deep1M 256, and
GloVe-100 100. The [node API](design/search-node-api.md) and the
[proxy API](design/distributed-routing.md#forwarding-and-errors) describe the
response fields and errors.

Compose logs are under `runs/<RUN_ID>/`, with one directory per proxy or node
process. Open the [log viewer](../viewer/run-log-viewer-v2.html) in a browser
from your checkout and choose a run folder. The
[experiment guide](experiments.md#inspect-the-results) explains the folder
layout for scenario runs and how to generate a plot.
