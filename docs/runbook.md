# Local playground runbook

You'll start three search nodes and a proxy on your computer. Each node loads
the same demo index. Send a query to the proxy and it picks a node to run the
search.

## Prepare the demo

Open a terminal in the project folder that contains `README.md` and `configs/`.
Run one command at a time. If you've already installed the project in `.venv`,
skip to the demo files below.

On Windows, use Git Bash. Create the environment with `py -3.12 -m venv .venv`
and use `.venv/Scripts/python.exe` wherever the examples say `.venv/bin/python`.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install -e . --no-deps
```

If the `assets/demo/` folder is missing, run this command. It creates the
index, a sample query, and the `nprobe` settings measured for that index.

```bash
.venv/bin/python scripts/make_demo_index.py --output assets/demo
```

If you already have the demo index and the `assets/demo/selection/` folder is
missing, run this command.

```bash
.venv/bin/python scripts/make_demo_index.py --output assets/demo --selection-only
```

## Set up a playground folder

Put your copies of the configs under `runs/`. These steps use a new folder
named `local-playground`. If you already have one, pick a new name and use it
in the commands below. If you need the parent folder, run `mkdir runs` first.

```bash
mkdir runs/local-playground
cp configs/service-local.example.yaml runs/local-playground/node.yaml
cp configs/proxy-local.example.yaml runs/local-playground/proxy.yaml
```

Open the copied `node.yaml` in your editor. Find these settings and change
their values. The paths start at the folder containing `node.yaml`, so
`../../assets` goes up two folders to the project's `assets` folder.

```yaml
index:
  path: ../../assets/demo/index.faiss
  manifest_path: ../../assets/demo/index-manifest.json
selection_path: ../../assets/demo/selection/selection.json
output_root: ./logs
```

Each node starts by searching five index lists per query. Its health controller
can move `nprobe`, the number of lists it searches, between 5 and 8.

Open the copied `proxy.yaml` and set `output_root: ./logs` there too.
The template uses `health_p2c` routing and already lists the three nodes on
ports 8001, 8002, and 8003.

### Optional node configs

If you want to give each node its own queue size, thread count, or health
budget, make three copies of your edited `node.yaml`.

```bash
cp runs/local-playground/node.yaml runs/local-playground/node-1.yaml
cp runs/local-playground/node.yaml runs/local-playground/node-2.yaml
cp runs/local-playground/node.yaml runs/local-playground/node-3.yaml
```

In each copy, set `node_id` and the `port` inside the `http` block.

| File | `node_id` | `http.port` |
|---|---|---:|
| `node-1.yaml` | `node-1` | 8001 |
| `node-2.yaml` | `node-2` | 8002 |
| `node-3.yaml` | `node-3` | 8003 |

## Start the processes

Open four terminal tabs in the project folder. Leave each tab open while its
process is running.

### Terminal 1 (proxy)

```bash
.venv/bin/python -m vdb.proxy.main --config runs/local-playground/proxy.yaml --index-manifest assets/demo/index-manifest.json
```

Open [the proxy health page](http://127.0.0.1:9000/health) in your browser.
Before you start the nodes, it should show `"ready": false` and `"up_nodes": 0`.

### Terminal 2 (node 1)

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node.yaml --node-id node-1 --port 8001
```

### Terminal 3 (node 2)

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node.yaml --node-id node-2 --port 8002
```

### Terminal 4 (node 3)

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node.yaml --node-id node-3 --port 8003
```

If you made separate node configs, give each launch command its own file.
For example, node 2 reads its ID and port from `node-2.yaml` with this command.

```bash
.venv/bin/python -m vdb.service.main --config runs/local-playground/node-2.yaml
```

### Check the setup

Open [the proxy status page](http://127.0.0.1:9000/status). Refresh it until you
see `"up_nodes": 3`. The proxy checks each node's name and index before marking
it `up`.

Use [the demo query in Postman](#send-a-search) to send a search. Expect HTTP 200
and ten neighbor IDs in `ids`. In the response headers, `X-Proxy-Node` shows
which node answered.

### Change a setting and rerun

- To see round robin, stop the proxy with Ctrl+C, set `policy: round_robin`
  in `proxy.yaml`, and start it again. Send a few searches and watch
  `X-Proxy-Node` cycle through the three nodes.
- With `health_p2c`, the proxy picks two ready nodes at random. It uses the
  higher score if both scores are fresh and the gap is large enough. Otherwise,
  the node with fewer active searches wins. A tie goes to the first node picked.
- To check recovery, stop one node with Ctrl+C and refresh the status page
  until the node shows `down`. The other two keep serving searches. Run the
  stopped node's launch command again and watch it return to `up` with a new
  `run_id`.
- To change a node setting, stop that process, edit its YAML, and start it again.
  If you change its ID or port, edit its entry in `proxy.yaml` and restart the
  proxy too.

When you're done, press Ctrl+C in each terminal. Every start gets a new folder
under `runs/local-playground/logs/`. Open `manifest.json` first to check the
settings and see whether shutdown completed. `requests.jsonl` records searches,
the proxy's `nodes.jsonl` records nodes going up or down, and the node's
`control.jsonl` records decisions about how many index lists to search.

## API doc

In Postman, save the addresses below as environment variables. Then
`{{proxy}}/status` means `http://127.0.0.1:9000/status`. For Docker, set the
variables to the published addresses and ports you can reach from Postman.
Use the API paths below with either setup. The `url` shown in proxy status is
the address the proxy uses to reach a node.

| Variable | Local value |
|---|---|
| `proxy` | `http://127.0.0.1:9000` |
| `node1` | `http://127.0.0.1:8001` |
| `node2` | `http://127.0.0.1:8002` |
| `node3` | `http://127.0.0.1:8003` |

### Proxy

| Method and URL | Response |
|---|---|
| `GET {{proxy}}/health` | HTTP 200 when the proxy is accepting searches and at least one node is `up`. Otherwise HTTP 503. Fields are `ready`, `up_nodes`, `proxy_id`, and `proxy_run_id`. |
| `GET {{proxy}}/status` | HTTP 200 even with zero nodes up. Includes the health fields, `schema_version`, active `policy`, expected `index_id`, and a `nodes` list. |
| `POST {{proxy}}/search` | Chooses a verified node and makes one attempt. A verified reply keeps the node's HTTP status and body. The `X-Proxy-Node` header identifies the node that replied. |

Each entry in `nodes` has `node_id`, `url`, and `state` (`unverified`, `up`, or
`down`). Use `reason` and `poll_failures` to see why a node is unavailable,
`run_id` to spot a restart, and `inflight` to see how many searches it is
handling through the proxy. Its last accepted score appears in `health`,
with `health_seq`, `health_age_ms`, and `health_source`.

### Send a search

In Postman, choose `POST` and enter `{{proxy}}/search`. You can also paste
`http://127.0.0.1:9000/search` directly. Open **Body**, choose **raw**, then
choose **JSON**. Check that the request header `Content-Type` is
`application/json`. Paste the demo query below and click **Send**.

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

Each query has two fields. Use a string of 1–128 characters for `request_id`
and one number per index dimension in `vector`. The demo index needs 16
numbers. Change `request_id` between sends to find each search in the logs.
The same body works for direct node searches.

A successful reply includes neighbor `ids`, `distances`, `nprobe` (how many
index lists the node searched), and `timing_ms` for queue wait and search. The
proxy passes through `X-Node-Run-Id` and, when the node has a health score,
`X-Node-Health` and `X-Node-Health-Seq`.

Proxy-generated search errors include `proxy_id`, `request_id` (or `null`), and
`error.code` and `error.message`. Check the code to distinguish a busy node
from a pool with zero ready nodes.

| HTTP | Proxy error code | Meaning |
|---|---|---|
| 413 | `request_too_large` | The request body exceeds 1 MiB. |
| 502 | `upstream_unreachable`, `upstream_failed`, `upstream_run_mismatch` | A connection failed, the exchange failed, or the reply's run ID was missing or unexpected. |
| 503 | `no_available_node`, `proxy_busy`, `observation_failed` | Zero nodes are up, the selected node has zero proxy slots free, or the proxy has stopped admitting requests after a logging or background task failure. |
| 504 | `upstream_timeout` | The node exchange exceeded a timeout. |

The proxy can also relay node errors, such as `422 invalid_query`,
`415 unsupported_media_type`, and `503 queue_full`. See the
[forwarding contract](design/distributed-routing-implementation.md#44-forwarding-post-search).

### Search nodes

Use `{{node1}}`, `{{node2}}`, or `{{node3}}` for direct checks.

| Method and URL | Response |
|---|---|
| `GET {{node1}}/health` | HTTP 200 when the node is ready, otherwise 503. Includes node and run IDs, index ID, mode, and current `nprobe`. |
| `GET {{node1}}/status` | Readiness, queue depth, counters, health score and sample sequence, and the latest controller decision summary. |
| `GET {{node1}}/config` | Node identity, index manifest, search mode, `nprobe`, queue size, thread counts, and health and controller settings. |
| `POST {{node1}}/search` | Searches this node using the same JSON body as the proxy. |

See the [full search-node API](design/search-node-api.md) for field names and
error details.
