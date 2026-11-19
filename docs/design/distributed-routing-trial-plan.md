# Distributed routing development plan

Scope ends at local deployment and functional smoke checks with the demo index.
Behavior and defaults come from the [implementation specification](distributed-routing-implementation.md).

## Checkpoint 1 — Prepare the search node for replication

**Input.** A Python 3.12 environment from `requirements.lock` with the project installed,
and `configs/service-local.example.yaml`.
If the demo assets are absent, run `python scripts/make_demo_index.py --output assets/demo`.
If the existing demo index needs a selection, add `--selection-only` to that command.
For this checkpoint's fixed-mode check, copy the demo YAML in `configs/`, set
`mode: fixed`, and remove the `controller` block. Use a fresh output directory.

**Work.** In `src/vdb/service/`, add and validate `--node-id`, `--host`, `--port`, and
`--faiss-threads` after loading the YAML. Add the 100 ms default health cache refresh and
lifecycle cleanup. Attach the run ID and cached health headers to search replies.
Update `search-node-api.md` and point `distributed-integration.md` to the new contract.

**Acceptance.** Launch `node-1` on `127.0.0.1:8001` with CLI overrides. Check the resolved
node ID and FAISS thread count in `/config`. Send `assets/demo/query.json` and a wrong-dimension
vector. Verify `200` with ten neighbors and `422 invalid_query`, both with `X-Node-Run-Id`,
`X-Node-Health`, and `X-Node-Health-Seq`. Compare a reply and a `/status` result
on the same sequence to confirm they use the same score. After the next sample,
`/status` shows the same run ID and a higher sequence. With health disabled,
confirm only `X-Node-Run-Id` appears. Stop cleanly.

## Checkpoint 2 — Start a proxy and verify the replica pool

**Input.** Checkpoint 1, `assets/demo/index-manifest.json`, and a copy of
[`configs/proxy-local.example.yaml`](../../configs/proxy-local.example.yaml).
The template listens on `127.0.0.1:9000`. For this two-node check, keep
`node-1` on port `8001` and `node-2` on port `8002` in the copy.

**Work.** Declare HTTPX as a runtime dependency in `pyproject.toml`. Add `src/vdb/proxy/`
with `main.py`, `config.py`, `api.py`, `poller.py`, and `routing.py`. Validate config and
manifest, launch single-worker Uvicorn, and implement `/health` and `/status`. Poll each
replica, verify its identity and manifest via `/config`, and track state, revisions, run IDs,
and sequenced health observations according to spec §4.2.

**Acceptance.** Run `python -m vdb.proxy.main --config PATH --index-manifest assets/demo/index-manifest.json`
before starting the replicas. Expect `/health` to return `503` with zero `up` nodes. Start both
replicas on the demo index. Expect `/health` to return `200` and `/status` to show two `up`
nodes with the expected index, distinct run IDs, and health observations. Relaunch with a
different valid expected manifest and confirm both replicas stay ineligible with `index_mismatch`.

## Checkpoint 3 — Route searches and verify recovery and accounting

**Input.** Checkpoint 2's native two-node setup, the demo query, a fresh shared run directory
per launch, and a temporary local HTTP stub for controlled scores, delays, and reply headers.

**Work.** Implement both policies in `routing.py` and bounded `POST /search` forwarding in
`api.py`. Reserve capacity before awaiting, make at most one upstream attempt, check the
reply run ID, and release the slot on every exit. Apply the spec's error mapping, deadlines,
and cancellation behavior. Add `telemetry.py` with a bounded writer, request and node events,
manifest finalization. Shut down gracefully on writer or
background-task failure.

**Acceptance.** Use a few HTTP requests or a short temporary driver to check the following.

- Sequential `round_robin` requests alternate `X-Proxy-Node` on a stable pool. For `health_p2c`,
  use the stub to confirm higher fresh health wins above the deadband. With stale or close
  scores, fewer in flight wins and equal counts choose the first sampled node. Compare each
  decision with the logged view and candidate order.
- Verify a real demo query returns ten neighbors through the proxy. Use captured stub
  replies to check byte-for-byte body and status passthrough for `200`, `422 invalid_query`,
  and `503 queue_full`. Confirm a body over 1 MiB returns `413 request_too_large`.
- Stop and restart one replica. Verify routing to the remaining node and the restarted
  replica's return to `up` with a new run ID. Use the stub to verify a late old-run reply
  leaves the new run's score intact, and an unexpected reply run ID yields
  `502 upstream_run_mismatch` followed by poll recovery. Stop both replicas and expect
  `503 no_available_node`.
- Delay a stub reply to get `504 upstream_timeout`. Send overlapping requests with a one-slot
  cap to get `503 proxy_busy`, and disconnect a client during forwarding. Confirm the affected
  in-flight counts return to zero and the stub receives at most one call per request.
- Stop gracefully and verify `requests.jsonl`, `nodes.jsonl`, and `manifest.json`.
  Check `received == sum(outcomes.values()) == request row count`, `status=complete`, and
  `observation_complete=true`. Force a JSONL write error with the manifest path still writable.
  Verify admission stops and the proxy exits with a failed manifest and nonzero status.

## Checkpoint 4 — Deploy and smoke-check with local Compose

**Input.** Checkpoint 3, Docker Compose, the demo assets, and a fresh `runs/<trial_id>/` directory for each launch.

**Work.** Add `deploy/Dockerfile`, `deploy/compose.local.yaml`, `deploy/proxy.local.yaml`,
`deploy/.env.example`, and `.dockerignore`. Build one Python 3.12 image for the host architecture.
Configure three replicas with unique IDs, loopback-published ports, spec stop-grace settings,
read-only input mounts, and the shared writable run mount. For smoke checks use a temporary
override with the demo manifest, health-enabled demo YAML, and a two-node proxy upstream list.

**Acceptance.** Copy `deploy/.env.example` to `deploy/.env` and set `TRIAL_ID`. Render the
standard three-node config with `docker compose --env-file deploy/.env -f deploy/compose.local.yaml config`.
Add the smoke override and run `up --build -d proxy node-1 node-2`. Confirm both replicas load
the demo index and reach `up`. Use a fresh launch for each policy and verify successful searches
through the published proxy port. Restart a replica and confirm it returns to `up` with a new
run ID. Run `down` and verify the proxy and node run directories appear on the host with
complete graceful-stop manifests.
