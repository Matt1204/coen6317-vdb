# Benchmark experiments

The report used an Apple M3 host with eight vCPUs available to Docker. Each
normal search node had one CPU, one FAISS thread, one BLAS thread, and a
32-slot queue. The slow node had half a CPU. Each dataset uses a fixed
held-out query pool and seeded query order. The scenario YAML files define
CPU quotas, warm-up, traffic phases, routing policies, and node configs.
Use the same settings across the compared runs and record the host resources
alongside the measurements.

## Observed results

Delivery is the share of scheduled queries answered within the load phase.
Mean Recall@10 and end-to-end p95 latency are measured over successful replies.
Fixed `nprobe` was 512 for SIFT1M and GloVe-100 and 256 for Deep1M.

### Scale Out

One search node → three search nodes at 150 QPS for 30 seconds, with round-robin routing.

| Dataset | Delivery (%) | Recall@10 | p95 (ms) |
|---|---:|---:|---:|
| SIFT1M | 74.53 → 99.62 | 0.9995 → 0.9995 | 293.1 → 15.4 |
| Deep1M | 58.51 → 94.47 | 0.9993 → 0.9995 | 247.2 → 290.7 |
| GloVe-100 | 59.00 → 99.98 | 0.9982 → 0.9982 | 296.4 → 22.3 |

The Deep1M three-node repeat delivered 99.91% at 42.0 ms p95. The single-node
measurement in that repeat exceeded the load generator's pacing limits.

### Weak Node

Round robin → health-aware routing with three nodes at 1, 1, and 0.5 CPU.

| Dataset | Offered QPS | Delivery (%) | Recall@10 | p95 (ms) |
|---|---:|---:|---:|---:|
| SIFT1M | 135 | 76.81 → 99.98 | 0.9997 → 0.9996 | 304.4 → 22.8 |
| Deep1M | 135 | 87.63 → 99.95 | 0.9995 → 0.9995 | 298.6 → 56.3 |
| GloVe-100 | 135 | 99.98 → 99.98 | 0.9984 → 0.9984 | 15.7 → 19.1 |
| GloVe-100 | 180 | 71.57 → 99.89 | 0.9982 → 0.9981 | 302.3 → 70.0 |

### Probe Shift

Fixed `nprobe` → adaptive `nprobe` on three nodes with round-robin routing.
The adaptive values come from the listed phase of a separate run. The within-budget rate
counts successful replies whose node queue plus search time met the budget
(10 ms for SIFT1M and GloVe-100, 32 ms for Deep1M) as a share of scheduled queries.

| Dataset | Offered QPS | Delivery (%) | Within budget (%) | Recall@10 | p95 (ms) |
|---|---:|---:|---:|---:|---:|
| SIFT1M | 150 → 150 | 99.62 → 99.96 | 98.40 → 97.12 | 0.9995 → 0.9997 | 15.4 → 15.7 |
| Deep1M | 150 → 180 | 94.47 → 99.65 | 75.51 → 96.71 | 0.9995 → 0.9963 | 290.7 → 60.3 |
| Deep1M (fixed repeat) | 150 → 180 | 99.91 → 99.65 | 96.20 → 96.71 | 0.9995 → 0.9963 | 42.0 → 60.3 |
| GloVe-100 | 150 → 150 | 99.98 → 99.96 | 93.40 → 96.00 | 0.9982 → 0.9682 | 22.3 → 29.3 |

![Observed nprobe by node over time for SIFT1M, Deep1M, and GloVe-100](figures/changing-load.png)

Numbers above each phase show the offered QPS.

## Calibrate on one CPU

Use the [Python environment from the README](../README.md#build-and-installation)
and start Docker with Compose. Run the commands from the repository root. The
host runs the load generator and Docker runs the proxy and search nodes.

[Download and verify the dataset](datasets.md#download-and-verify) and
[prepare it and build its index](datasets.md#build-the-index). The default
offline YAML uses four FAISS threads. The report measured calibration in
Docker with one CPU and one FAISS and BLAS thread. Use the following commands
after `build` and before `select` has created the dataset's selection directory.

Build the image used by both calibration and the online experiments.

```bash
docker build -t coen6317-vdb:local -f deploy/Dockerfile .
```

Set `dataset` to `sift1m`, `deep1m`, or `glove100`. Config paths are relative
to the YAML file. The copy under `runs/` still points to `../assets/` and
uses a separate directory for the calibration measurements.

```bash
dataset=sift1m
mkdir -p runs
offline_config="runs/offline-${dataset}-docker.yaml"
sed -e 's/^  faiss: 4$/  faiss: 1/' \
    -e 's|/calibration/development-v1$|/calibration/report|' \
    -e 's/^  purpose: development$/  purpose: official/' \
    -e 's/^  machine_id:.*/  machine_id: local-docker/' \
    "configs/offline-${dataset}.yaml" > "$offline_config"

(
  set -e
  for stage in calibrate select; do
    docker run --rm --cpus 1 --user "$(id -u):$(id -g)" \
      --mount "type=bind,source=$PWD/assets,target=/srv/vdb/assets" \
      --mount "type=bind,source=$PWD/runs,target=/srv/vdb/runs,readonly" \
      coen6317-vdb:local python -m vdb.offline.main "$stage" --config "$offline_config"
  done
)
```

The calibration curve is in
`assets/derived/<dataset>/calibration/report/summary.csv`. The selection
is in `assets/derived/<dataset>/selection/recall90-v2/`, where the stock
node configs expect it. The controller in the changing-load scenarios
uses the calibrated subset 64, 128, 256, and 512.

## Run the scenarios

| Dataset | Adding search nodes (Scale Out) | Changing load (Probe Shift) | One slow search node (Weak Node) |
|---|---|---|---|
| SIFT1M | [`scale-out.yaml`](../configs/experiments/scale-out.yaml) | [`probe-shift.yaml`](../configs/experiments/probe-shift.yaml) | [`weak-node.yaml`](../configs/experiments/weak-node.yaml) |
| Deep1M | [`deep1m-scale-out.yaml`](../configs/experiments/deep1m-scale-out.yaml) | [`deep1m-probe-shift.yaml`](../configs/experiments/deep1m-probe-shift.yaml) | [`deep1m-weak-node.yaml`](../configs/experiments/deep1m-weak-node.yaml) |
| GloVe-100 | [`glove100-scale-out.yaml`](../configs/experiments/glove100-scale-out.yaml) | [`glove100-probe-shift.yaml`](../configs/experiments/glove100-probe-shift.yaml) | [`glove100-weak-node.yaml`](../configs/experiments/glove100-weak-node.yaml) |

- **Scale Out** compares one and three nodes at fixed `nprobe` and the same
  offered rate. The three-node run also supplies the fixed-`nprobe` comparison
  for the adaptive run at the closest offered rate.
- **Probe Shift** drives three adaptive nodes with a schedule that rises and
  then falls. The proxy uses round robin while each node adjusts `nprobe`.
- **Weak Node** compares round robin and health-aware routing at fixed
  `nprobe`. The runner reuses the same three nodes across both policies.

For SIFT1M, for example, run one block per scenario. Use the filenames in the
table for the other datasets.

```bash
.venv/bin/python scripts/run_scenario.py configs/experiments/scale-out.yaml --blocks 1
.venv/bin/python scripts/run_scenario.py configs/experiments/probe-shift.yaml --blocks 1
.venv/bin/python scripts/run_scenario.py configs/experiments/weak-node.yaml --blocks 1
```

[`run_scenario.py`](../scripts/run_scenario.py) starts and stops its own Compose
project and chooses a loopback port for the proxy. Run one scenario at a time
so it has the host resources it expects. Each block runs all configurations
for that scenario in seeded order. Use `--blocks 2` for a repeat or
`--arm <name>` to run one configuration.

The GloVe-100 Weak Node YAML uses 180 requests/s. To repeat the additional
135 requests/s comparison in the report, make a copy with that measurement
rate and use the same node configs.

```bash
mkdir -p runs/scenarios
sed -e 's/schedule: "180:30"/schedule: "135:30"/' \
    -e 's|node_config: \.\./|node_config: ../../configs/|' \
    configs/experiments/glove100-weak-node.yaml > runs/scenarios/glove100-weak-node-135.yaml
.venv/bin/python scripts/run_scenario.py runs/scenarios/glove100-weak-node-135.yaml
```

## Inspect the results

Each invocation prints a new directory under `runs/`. In that directory,
`scenario.yaml` and `inputs/` record the effective settings and Docker image
ID. `execution.json` records configuration order, process IDs, and exit codes.
Check for `"status": "complete"` in `execution.json` and an empty
`invalid_reasons` list in each measurement summary. The runner marks a block
invalid if it drops scheduled arrivals, misses the configured scheduler lag
limits, or loses a stable node or proxy identity. Service timeouts and
rejections count as experiment outcomes.

| Scenario | Measurement folder relative to the run directory |
|---|---|
| Scale Out | `block-01/<arm>/runner/` |
| Probe Shift | `block-01/adaptive/runner/` |
| Weak Node | `block-01/runner-<arm>/`, with shared node logs in `block-01/` |

In `summary.json`, read each phase's `completed_in_phase` divided by
`planned_requests` for delivery, `mean_recall_successful` for Recall@10, and
`e2e_success_ms_p95` for end-to-end tail latency from planned arrival.
For the report's within-budget comparison, join successful rows in
`sent-requests.jsonl` to node `requests.jsonl` by request and service run ID.
Use the Probe Shift budget for both the fixed and adaptive runs. It is 10 ms
for SIFT1M and GloVe-100 and 32 ms for Deep1M. Count replies with node
queue-plus-search time (`service_ms`) at or below that budget, then divide
by the phase's planned requests.

The [log viewer](../viewer/run-log-viewer-v2.html) opens the arm directory for
Scale Out or Probe Shift and the shared block directory for Weak Node. To
plot the changing load and `nprobe` traces, use the newly generated run
directory in the example.

```bash
.venv/bin/python -m pip install -e '.[report]'
probe_run=runs/probe-shift-YOUR-RUN-ID
.venv/bin/python scripts/plot_experiment.py probe-steps "$probe_run/probe-steps.png" \
  --run 'SIFT1M Probe Shift' "$probe_run/block-01/adaptive/runner"
```

Keep the generated logs and plots in the local run directory. To replay one
of your runs, pass its archived `scenario.yaml` to `run_scenario.py` with the
recorded image and prepared dataset available locally.
