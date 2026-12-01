# Vector search runbook

The system has one proxy and three search nodes. The proxy routes each search
to a ready node. All nodes use the same index.

Run commands from the repository root. On Windows, use Git Bash and replace
`.venv/bin/python` with `.venv/Scripts/python`.

| Goal | Section |
|---|---|
| Reproduce an experiment scenario | [Versioned scenarios](#versioned-scenarios) |
| Run the prepared index with Docker | [Docker Compose](#docker-compose) |
| Try the demo index in separate terminals | [Local demo](#local-demo) |
| Send a request with Postman | [API](#api) |

## Versioned scenarios

Prepare the dataset through `select` using the [dataset setup guide](dataset-setup.md).
Build the local Docker image from the checkout:

```bash
docker build -t coen6317-vdb:local -f deploy/Dockerfile .
.venv/bin/python scripts/run_scenario.py configs/experiments/probe-shift.yaml
```

The [scenario files](../configs/experiments/) define the arms, per-node CPU
quotas, node and proxy settings files, traffic, warm-up, block count, and
seeds. Paths to settings are relative to the scenario YAML. For scheduled
traffic, `runner.max_send_rps` caps aggregate send starts in any rolling
second. The [SIFT1M experiment plan](design/sift1m-experiment-plan.md) sets
that cap to 275 rps and specifies the full arm sets. The runner starts an
isolated Compose project on a loopback port. Use `--arm` to run a subset of
the arms.

```bash
.venv/bin/python scripts/run_scenario.py configs/experiments/weak-node.yaml \
  --blocks 1 --arm health-tolerant
```

Each run under `runs/<scenario>-<timestamp>-<id>/` saves:

| File | Contents |
|---|---|
| `scenario.yaml` and `inputs/` | Replayable scenario with the selected arms, effective block count, Docker image ID, and copies of the Compose, node, and proxy inputs |
| `execution.json` | Planned arm order, process IDs, and the outcome of each arm |
| `block-NN/.../setup/` | Effective node and proxy YAML, rendered Compose config, and the executed runner arguments |
| `block-NN/.../runner*/` | Runner config with index and query split IDs, request logs, and metrics |

Replay an archived run by giving `scripts/run_scenario.py` its
`runs/<run-id>/scenario.yaml`. Have the recorded image and prepared dataset
available locally. In the viewer, open the arm folder for Scale Out or
Probe Shift and the block folder for Weak Node. A Weak Node block shares
node logs and has a separate `runner-<arm>` folder for each policy.
The [SIFT1M results](validation/sift1m-formal-results.md) give the formal replay
commands and the archived runs' locations.

## Docker Compose

### 1. Prepare the run

1. Start Docker Desktop or Docker Engine.
2. Stop any local proxy or node processes to free ports `8001`-`8003` and `9000`.
3. Follow the [dataset setup guide](dataset-setup.md) through `select`.

Create `deploy/.env` if it does not exist:

```bash
cp deploy/.env.example deploy/.env
```

Set the dataset, node mode, and routing policy:

```bash
DATASET=sift1m
MODE=fixed
POLICY=health_p2c
NODE_CPUS=1
```

- `DATASET`: `sift1m`, `deep1m`, or `glove100`
- `MODE`: `fixed`, `latency`, or `health`. The formal SIFT1M Probe Shift
  profile is `health-probe-shift`.
- `POLICY`: `health_p2c_tolerant`, `health_p2c`, `p2c_inflight`, or `round_robin`

Create one run folder per launch. The script creates `runs/<RUN_ID>/` and writes
`RUN_ID` to `deploy/.env`.

```bash
python3 scripts/prepare_run.py
```

On Windows, run `py -3.12 scripts/prepare_run.py`.

### 2. Start the services

Check the rendered Compose file, then start the proxy and nodes in the
background:

```bash
docker compose --env-file deploy/.env -f deploy/compose.local.yaml config
docker compose --env-file deploy/.env -f deploy/compose.local.yaml up --build -d
```

use Proxy's endpoint [http://127.0.0.1:9000/status](http://127.0.0.1:9000/status) and wait for `"up_nodes": 3`.

### 3. Send a request run

For one request, use [Send a search](#send-a-search).

For a normal-scenario SIFT1M run of 500 requests:

```bash
.venv/bin/python scripts/send_500_req.py
```

The script needs the local SIFT1M artifacts and a ready proxy. It writes
`summary.json` and `sent-requests.jsonl` under
`runs/<RUN_ID>/sent-searches/`. Repeating it creates `sent-searches-2/`, then
`sent-searches-3/`.

For a configurable baseline or traffic schedule, use
`scripts/run_distributed_load.py`. It writes under `runs/<RUN_ID>/runner/` and
also records Recall@10, controller-visible phases and scheduler lag.
Here `--scenario` labels the logs. Compose and the CLI flags set up the run:

```bash
# 2,000 closed-loop requests with 24 workers.
.venv/bin/python scripts/run_distributed_load.py \
  --scenario baseline-2000 --dataset sift1m --count 2000 --concurrency 24

# Planned open-loop traffic, sharded across four generator processes.
.venv/bin/python scripts/run_distributed_load.py \
  --scenario probe-shift --dataset sift1m \
  --schedule 90:16,150:16,210:18,240:20,270:24,90:22 --processes 4 --max-send-rps 275
```

The scheduled runner uses one shared clock across its processes. The summary
reports successful end-to-end p50/p95/p99 from planned arrival, failure counts,
Recall@10, successful completions within each plateau, and completions after
it. A run with invalid pacing still saves its raw logs and returns a nonzero
exit code. Pass `--deadline-ms 250` to include the historical on-time and
useful-recall fields.

See the [SIFT1M experiment plan](design/sift1m-experiment-plan.md) for the workloads.

To run the single-node Scale Out arm by itself, select it from the versioned
scenario.

```bash
.venv/bin/python scripts/run_scenario.py configs/experiments/scale-out.yaml --arm one-node
```

### 4. Stop and inspect logs

```bash
docker compose --env-file deploy/.env -f deploy/compose.local.yaml down
```

Logs stay under `runs/<RUN_ID>/`. Each service run gets its own `proxy-*` or
`node-*` folder.

Open the [run log viewer](../viewer/run-log-viewer-v2.html) from your checkout in a
browser and use **Open run folder** to select the arm or shared block. The
viewer works offline.

| File | Written by | Contents |
|---|---|---|
| `manifest.json` | Proxy and nodes | Settings and run status. A clean stop ends with `"status": "complete"`. |
| `requests.jsonl` | Nodes | One request and its result per line. |
| `nodes.jsonl` | Proxy | Node up and down observations. |
| `control.jsonl` | Adaptive nodes | Changes to `nprobe`. Empty in fixed mode. |

Install the optional plotting dependency with
`.venv/bin/python -m pip install -e '.[report]'`. For a completion curve,
pass runner directories with matching schedules and query splits.

```bash
weak_block=runs/weak-node-YOUR-RUN-ID/block-01
.venv/bin/python scripts/plot_experiment.py completion weak-node.pdf --phase 1 \
  --run 'Round robin' "$weak_block/runner-round-robin" \
  --run 'Tolerant health P2C' "$weak_block/runner-health-tolerant"

probe_arm=runs/probe-shift-YOUR-RUN-ID/block-01/adaptive
.venv/bin/python scripts/plot_experiment.py probe-steps probe-steps.png \
  --run 'SIFT1M Probe Shift' "$probe_arm/runner"
```

The completion command prints Recall@10 and failure counts for each arm.
The `probe-steps` command uses the node logs alongside the
runner directory to plot scheduled and actual request rates and one
controller step line per replica.

## Local demo

This path builds a small synthetic index and runs each service in its own
terminal.

### 1. Install

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install -e . --no-deps
```

Skip this step if `.venv` already has the project installed.

### 2. Build the demo

```bash
.venv/bin/python scripts/make_demo_index.py --output assets/demo
```

Skip this if `assets/demo/index.faiss` and
`assets/demo/selection/selection.json` already exist. If only the selection is
missing, run the same command with `--selection-only`.

### 3. Copy the configs

```bash
mkdir -p runs/local-demo
cp configs/service-local.example.yaml runs/local-demo/node.yaml
cp configs/proxy-local.example.yaml runs/local-demo/proxy.yaml
```

Paths in the YAML files are relative to the file. Set these values in
`node.yaml`:

```yaml
index:
  path: ../../assets/demo/index.faiss
  manifest_path: ../../assets/demo/index-manifest.json
selection_path: ../../assets/demo/selection/selection.json
output_root: ./logs
```

In `proxy.yaml`, set `output_root: ./logs`. Its node list already points to
ports `8001`-`8003`.

### 4. Start the services

Open four terminals in the repository root.

Proxy:

```bash
.venv/bin/python -m vdb.proxy.main --config runs/local-demo/proxy.yaml --index-manifest assets/demo/index-manifest.json
```

Nodes:

```bash
# Terminal 2
.venv/bin/python -m vdb.service.main --config runs/local-demo/node.yaml --node-id node-1 --port 8001

# Terminal 3
.venv/bin/python -m vdb.service.main --config runs/local-demo/node.yaml --node-id node-2 --port 8002

# Terminal 4
.venv/bin/python -m vdb.service.main --config runs/local-demo/node.yaml --node-id node-3 --port 8003
```

### 5. Check and stop

Refresh [the proxy status page](http://127.0.0.1:9000/status) until it shows
`"up_nodes": 3`. Send the demo query from [Send a search](#send-a-search). You
should get HTTP 200 and ten IDs.

Press Ctrl+C in all four terminals to stop. To test another routing policy,
stop the proxy, change `policy` in `proxy.yaml`, and restart it. Logs are under
`runs/local-demo/logs/`.

## API

Both setups use the same local addresses.

| Postman variable | Address |
|---|---|
| `proxy` | `http://127.0.0.1:9000` |
| `node1` | `http://127.0.0.1:8001` |
| `node2` | `http://127.0.0.1:8002` |
| `node3` | `http://127.0.0.1:8003` |

### Proxy

| Request | What it does |
|---|---|
| `GET {{proxy}}/health` | Returns 200 when the proxy can accept searches and at least one node is ready. |
| `GET {{proxy}}/status` | Shows the active policy, expected index, and state of each node. |
| `POST {{proxy}}/search` | Sends the query to a ready node and returns its reply. |

### Send a search

1. In Postman, choose `POST` and enter `http://127.0.0.1:9000/search`.
2. Choose **Body**, **raw**, and **JSON**.
3. Paste the request below and click **Send**.

Use a new 1-128 character `request_id` for each request so you can find it in the logs.

```json
{
  "request_id": "postman-demo-1",
  "vector": [
    0.06149243, 2.00228381, -0.97710991, 0.98085433,
    -0.72043216, 0.30710045, 1.24907851, -1.09698963,
    -0.75137305, 0.01644313, -0.65803885, -0.96920711,
    0.64688343, -1.11484587, 1.07808399, 0.17388795
  ]
}
```

This 16-dimensional vector works with the demo index. SIFT1M queries have 128
dimensions.

A successful reply contains up to ten `ids`, their `distances`, `timing_ms`, and
the `nprobe` used. `X-Proxy-Node` names the node that answered. Errors contain
`error.code` and `error.message`. See the [search node API
reference](design/search-node-api.md) and the [proxy forwarding
details](design/distributed-routing.md#forwarding-and-errors)
for the full field and error lists.

### Search nodes

| Request | What it does |
|---|---|
| `GET {{node1}}/health` | Shows whether this node is ready to search. |
| `GET {{node1}}/status` | Shows health, queue state, and recent activity. |
| `GET {{node1}}/config` | Shows the loaded index and active settings. |
| `POST {{node1}}/search` | Searches this node directly with the same JSON body. |
