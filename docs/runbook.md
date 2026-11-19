# Vector search runbook

The proxy receives search requests and sends each one to one of three search
nodes. All three nodes search the same index.

1. [Run the system in Docker](#a-run-the-system-with-docker-compose) to start all four services with one command.
2. [Run the system as separate processes](#b-run-the-system-as-separate-processes) to try the demo index and see each service in its own terminal.
3. [API doc](#api-doc) for Postman, a sample query, and the available URLs.

Run the commands from the project folder that contains `README.md`. On
Windows, use Git Bash.

---

## a. Run the system with Docker Compose

Start Docker Desktop or make sure Docker Engine is running. If you have the
separate processes running, stop them first to free ports 8001–8003 and 9000.

### Set up the run

Docker uses SIFT1M by default. Before you start, follow the [dataset setup
guide](dataset-setup.md) through the `select` step so the index and its search
settings are ready. For a quick test with the small demo index, use the
[separate-process setup](#b-run-the-system-as-separate-processes). The
[Compose smoke plan](design/distributed-routing-trial-plan.md#checkpoint-4--deploy-and-smoke-check-with-local-compose)
shows how to use the demo index in Docker.

If you haven't created `deploy/.env`, copy the template.

```bash
cp deploy/.env.example deploy/.env
```

Set a name for this run in `deploy/.env`.

```bash
TRIAL_ID=unique-run-name
```

Create a folder with the same name under `runs/`. Use a new name and folder for each run.

```bash
mkdir -p runs/unique-run-name
```

### Start and check the services

Run `config` to check the settings.
Then run `up` to build the image and start the proxy and three nodes. The containers keep running after the command returns.

```bash
docker compose --env-file deploy/.env -f deploy/compose.local.yaml config
docker compose --env-file deploy/.env -f deploy/compose.local.yaml up --build -d
```

Open [the proxy status page](http://127.0.0.1:9000/status). Refresh it until
you see `"up_nodes": 3`. The proxy checks each node's name and index before
sending it searches. To try a search, follow the [Postman steps](#send-a-search)
and use a vector from the dataset you chose in `deploy/.env`.

For a 500-query check with SIFT1M, run the command below in a terminal with the
project's Python environment set up. The script saves a summary and one log
entry per request in the new folder. Choose a fresh folder name for each check.

```bash
.venv/bin/python scripts/send_searches.py runs/sift1m-client-500
```

### Stop the services and read the logs

```bash
docker compose --env-file deploy/.env -f deploy/compose.local.yaml down
```

Find the service logs under `runs/unique-run-name/` on your computer.

| File | What it records |
|---|---|
| `manifest.json` | Settings and whether the run finished. Look for `"status": "complete"` after stopping. |
| `requests.jsonl` | Search requests and their results, one record per line. |
| `nodes.jsonl` | When the proxy saw a node come up or go down. |
| `control.jsonl` | Decisions the node made about how much of the index to search in adaptive mode. |

---

## b. Run the system as separate processes

If you started this project in Docker, use the `down` command above to free
the ports before starting the separate processes.

### Prepare the demo

Install Python 3.12 if you need it. On macOS or Linux, run these commands to
install the project. If you've already installed it in `.venv`, skip this block.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install -e . --no-deps
```

On Windows, create the environment with `py -3.12 -m venv .venv` and use
`.venv/Scripts/python.exe` in place of
`.venv/bin/python` throughout this guide.

If `assets/demo/` is missing, create the demo index, a sample query, and its
search settings.

```bash
.venv/bin/python scripts/make_demo_index.py --output assets/demo
```

If the index is already there and only `assets/demo/selection/` is missing,
run this command instead.

```bash
.venv/bin/python scripts/make_demo_index.py --output assets/demo --selection-only
```

### Copy the settings into a playground folder

Pick a new folder under `runs/` for your settings. This example uses
`local-playground`. If you use a different name, use it in the commands below
too.

```bash
mkdir -p runs/local-playground
cp configs/service-local.example.yaml runs/local-playground/node.yaml
cp configs/proxy-local.example.yaml runs/local-playground/proxy.yaml
```

Open the copied `node.yaml` and update the values below. Paths start from the
folder holding the YAML file. For example, `../../assets` goes up two folders
to reach the project's `assets/` folder.

```yaml
index:
  path: ../../assets/demo/index.faiss
  manifest_path: ../../assets/demo/index-manifest.json
selection_path: ../../assets/demo/selection/selection.json
output_root: ./logs
```

In the copied `proxy.yaml`, set `output_root: ./logs`. The template already
lists the three nodes on ports 8001–8003 and uses `health_p2c` to pick a node.

### Start the proxy and the nodes

Open four terminal tabs in the project folder. Run one command in each tab
and leave it open.

**Tab 1 (proxy)**

```bash
.venv/bin/python -m vdb.proxy.main --config runs/local-playground/proxy.yaml --index-manifest assets/demo/index-manifest.json
```

Open [the proxy health page](http://127.0.0.1:9000/health). Before the nodes
start, it shows `"ready": false` and `"up_nodes": 0`.

**Tab 2 (node 1)**

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node.yaml --node-id node-1 --port 8001
```

**Tab 3 (node 2)**

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node.yaml --node-id node-2 --port 8002
```

**Tab 4 (node 3)**

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node.yaml --node-id node-3 --port 8003
```

Refresh [the proxy status page](http://127.0.0.1:9000/status) until it shows
`"up_nodes": 3`. Then [send the demo query](#send-a-search). You should get
HTTP 200 and ten IDs in the reply.

### Change settings or stop the services

- To try a different routing policy, stop the proxy with Ctrl+C, edit
  `policy` in `proxy.yaml`, and start it again. `round_robin` takes turns
  across ready nodes. `health_p2c` picks two ready nodes at random and uses their
  health and active request counts to choose one.
- To see how the proxy handles a stopped node, press Ctrl+C in that node's tab.
  Watch it go `down` on `/status`. Start it again and watch it return to
  `up` with a new `run_id`.

Each start creates a new dated folder under `runs/local-playground/logs/`.
When you're done, press Ctrl+C in all four tabs. See the
[log file list](#stop-the-services-and-read-the-logs) for what to open.

### Optional settings for individual nodes

If you want different settings for each node, copy your edited `node.yaml`
three times.

```bash
cp runs/local-playground/node.yaml runs/local-playground/node-1.yaml
cp runs/local-playground/node.yaml runs/local-playground/node-2.yaml
cp runs/local-playground/node.yaml runs/local-playground/node-3.yaml
```

Set `node_id` and the `port` inside the `http` block in each file.

| File | `node_id` | `http.port` |
|---|---|---:|
| `node-1.yaml` | `node-1` | 8001 |
| `node-2.yaml` | `node-2` | 8002 |
| `node-3.yaml` | `node-3` | 8003 |

Start each node with its own file. For example, node 2 reads its name and port
from `node-2.yaml`.

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node-2.yaml
```

If you change a node's name or port, also update its entry in `proxy.yaml`
and restart the proxy.

---

## API doc

Docker and the separate processes use the same local addresses. You can paste
them into Postman or save them in a Postman environment. For example,
`{{proxy}}/status` opens `http://127.0.0.1:9000/status`. If you publish Docker
on different ports later, update the addresses in Postman.

| Postman variable | Address |
|---|---|
| `proxy` | `http://127.0.0.1:9000` |
| `node1` | `http://127.0.0.1:8001` |
| `node2` | `http://127.0.0.1:8002` |
| `node3` | `http://127.0.0.1:8003` |

### Proxy

| Request | What it does |
|---|---|
| `GET {{proxy}}/health` | Returns 200 when the proxy can accept searches and at least one node is ready. Otherwise returns 503. Look for `ready` and `up_nodes`. |
| `GET {{proxy}}/status` | Shows the active routing policy, the expected index, and the state of each node, even when all nodes are down. |
| `POST {{proxy}}/search` | Sends a query to one ready node and passes back its reply. The `X-Proxy-Node` response header names the node that answered. |

In `/status`, look at `state` and `reason` to see whether a node is ready.
`run_id` changes after a restart. `health` is the latest score the proxy
accepted, `health_age_ms` is its age, and `inflight` counts active searches
through that node. The `url` is the address the proxy uses to reach the node.

### Send a search

1. In Postman, choose `POST` and enter `http://127.0.0.1:9000/search`.
2. Open **Body**, choose **raw**, then choose **JSON**. Check that
   `Content-Type` is `application/json`.
3. Paste the query and click **Send**.

This sample is for the demo index. Use a vector from your selected dataset
when running a different index. For example, SIFT1M takes 128 numbers per
query and the demo takes 16.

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

Use 1–128 characters for `request_id`. Give each request a new ID so you can
find it in the logs. A successful response contains ten neighbor `ids`, their
`distances`, and `timing_ms` for the wait and search. It also includes
`nprobe`, the number of index lists searched.

`X-Node-Run-Id` identifies the node's current run. If the node reports a health
score, the reply also includes `X-Node-Health` and `X-Node-Health-Seq`.

If a search fails, read `error.code` and `error.message` in the response.

| HTTP | Error code | What happened |
|---|---|---|
| 413 | `request_too_large` | The query body exceeds 1 MiB. |
| 502 | `upstream_unreachable`, `upstream_failed`, `upstream_run_mismatch` | The proxy couldn't reach the node, couldn't read its reply, or couldn't verify which node run sent it. |
| 503 | `no_available_node`, `proxy_busy`, `observation_failed` | All nodes are unavailable, the chosen node has reached the proxy's request limit, or the proxy stopped taking requests after an internal failure. |
| 504 | `upstream_timeout` | The node took too long to reply. |

The proxy can also pass along node errors such as `422 invalid_query`,
`415 unsupported_media_type`, or `503 queue_full`. See the
[proxy design](design/distributed-routing-implementation.md#44-forwarding-post-search)
for the full response details.

### Search nodes

Use `node1`, `node2`, or `node3` in Postman to check a node directly.

| Request | What it does |
|---|---|
| `GET {{node1}}/health` | Returns 200 when the node is ready to search and 503 while it is unavailable. |
| `GET {{node1}}/status` | Shows the node's health, waiting requests, and recent activity. |
| `GET {{node1}}/config` | Shows which index and settings the node is using. |
| `POST {{node1}}/search` | Searches this node directly. Use the same JSON body as for the proxy. |

See the [search-node API reference](design/search-node-api.md) for all fields
and errors.
