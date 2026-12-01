# Deep1M experiment plan

## Pilot

### Objective

Measure the highest stable request rate tested on one 1-CPU Deep1M
search node at each fixed `nprobe` in `[32, 64, 128, 256, 512]`. Record the
first higher rate that shows node saturation when observed. Measure
node-local queue-plus-search p95 at low load so later controller settings
can account for the baseline cost of each probe.

Deep1M at probe 256 took 8.93 ms at p50 in the offline calibration,
compared with 7.34 ms for SIFT1M at probe 512.
[Same-host calibration](../validation/stage-1-calibration-memo.md)

### Setup and workloads

Use one host, one Docker image, and the saved 256-dimensional Deep1M
IVF-Flat index with 1,024 lists. Each run uses one replica, one search
worker, one FAISS thread, one BLAS thread, and a 32-slot waiting queue.
Draw requests from the 800 held-out queries. Use the round-robin proxy,
four open-loop runner processes, seed `20261121`, and a cap of 275 send
starts per rolling second. Reuse the proxy and runner timeouts from the
[SIFT1M pilot](../validation/pre-experiment-pilot-memo.md#configuration).

Keep `nprobe` fixed for each sweep. Warm up at 20 rps for 15 s. Run the
listed plateaus in ascending order for 20 s each.

| Fixed `nprobe` | CPU quota | Offered rate per plateau |
|---:|---:|---|
| 512 | 1 | 30 → 45 → 65 rps |
| 256 | 1 | 40 → 60 → 85 rps |
| 128 | 1 | 75 → 105 → 140 rps |
| 64 | 1 | 100 → 150 rps |
| 32 | 1 | 150 rps |

If 256 is selected as the fixed probe, use the same setup for one
0.5-CPU check at 25 → 35 → 45 rps.

### Acceptance criteria

- **Valid measurement.** Require zero generator drops, scheduler lag
  p95 ≤ 5 ms and p99 ≤ 100 ms, a rolling send peak within the cap, stable
  service run IDs, and complete request logs.
- **Stable plateau.** At least 99% of planned requests must return
  successfully within the plateau. Require no sustained buildup in node
  queue depth or wait in the last 10 s. Count timeouts and rejections as
  failures.
- **Pilot complete.** Each 1-CPU probe has at least one valid stable
  plateau. Report the highest passing rate and the first higher rate
  with node saturation if observed. If the top tested rate passes, report
  it as a lower bound. Record runner or proxy limits separately when
  they appear before node queue pressure. Repeat a plateau only to resolve
  a missing or ambiguous result needed to choose a workload.

Archive the resolved settings and logs under `runs/`. Report in-phase
delivery, end-to-end p50/p95/p99, failures, and node queue depth and wait
by plateau. Measure end-to-end latency from planned arrival to reply
receipt. Record node-local p95 during the last 10 s of warm-up for each
probe.

### Results

November 26, 2026. Each 1-CPU profile had a stable plateau. The first
four profiles passed at their highest tested rate. The supplementary
512 sweep passed at 45 rps and saturated at 65 rps. Local p95 is queue
plus search for successful requests in the last 10 s of the 20 rps warm-up.

| CPU quota | Fixed `nprobe` | Highest passing rate (rps) | In-phase delivery at that rate | Warm-up local p95 (ms) |
|---:|---:|---:|---:|---:|
| 1 | 512 | 45 (65 saturated) | 899 / 900 (99.89%) | 19.90 |
| 1 | 256 | ≥85 | 1,699 / 1,700 (99.94%) | 15.53 |
| 1 | 128 | ≥140 | 2,799 / 2,800 (99.96%) | 11.87 |
| 1 | 64 | ≥150 | 3,000 / 3,000 (100%) | 9.74 |
| 1 | 32 | ≥150 | 2,997 / 3,000 (99.90%), retry | 6.18 |
| 0.5 | 256 | 25 | 500 / 500 (100%), retry | 15.42 |

Probe 32 needed one retry after scheduler lag p99 reached 129.84 ms at
150 rps and the proxy logged 50 busy rejections and 10 timeouts. The retry
passed pacing with two timeouts and cleared its transient queues. Probe
128 at 140 rps also had a brief queue spike, which cleared for the last
five seconds.

At probe 512, every request at 45 rps returned successfully. At 65 rps,
queue depth p95 stayed at 20–21 per second over the final 10 s. The proxy
returned 1,226 upstream timeouts while runner scheduler lag p95/p99 was
1.22/1.76 ms. The sweep peaked at 66 sends in a rolling second.

We kept 256 as the fixed-probe candidate. Its 1-CPU sweep returned every
request eventually with 99.95% mean Recall@10. At 0.5 CPU, the initial
25 rps plateau had repeated queue bursts despite 99.60% in-phase delivery.
The 35 rps plateau failed pacing, with 9.74 ms scheduler lag p95. At
45 rps, in-phase delivery passed but queue depth p95 stayed at 5–9 per
second over the final five seconds. The isolated 25 rps retry cleared
both gates with zero failures and depth at most one.

The rolling send peak across all batches was 192 starts in one second.
Passing plateaus had complete logs, stable process IDs and zero generator
drops. The original four launches took about 7 minutes. The supplementary
512 sweep took 81 seconds, including Docker startup and teardown.

| CPU | Probe | Offered rps | In-phase / planned | Failures | E2E p50 / p95 / p99 (ms) | Queue depth p95 / max | Queue wait p95 (ms) | Verdict |
|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 512 | 30 | 600 / 600 | 0 | 24.11 / 27.16 / 116.68 | 1 / 5 | 0.109 | Pass |
| 1 | 512 | 45 | 899 / 900 | 0 | 23.58 / 28.30 / 68.05 | 1 / 3 | 0.135 | Pass |
| 1 | 512 | 65 | 74 / 1,300 | 1,226 | 169.69 / 303.37 / 320.24 | 20 / 21 | 299.845 | Saturated |
| 1 | 256 | 40 | 800 / 800 | 0 | 16.74 / 19.85 / 48.03 | 1 / 5 | 0.090 | Pass |
| 1 | 256 | 60 | 1,200 / 1,200 | 0 | 14.50 / 16.24 / 17.70 | 1 / 1 | 0.065 | Pass |
| 1 | 256 | 85 | 1,699 / 1,700 | 0 | 14.05 / 16.53 / 24.91 | 1 / 3 | 0.064 | Pass |
| 1 | 128 | 75 | 1,500 / 1,500 | 0 | 10.25 / 12.31 / 30.57 | 1 / 8 | 0.068 | Pass |
| 1 | 128 | 105 | 2,099 / 2,100 | 0 | 9.61 / 11.84 / 22.71 | 1 / 5 | 0.074 | Pass |
| 1 | 128 | 140 | 2,799 / 2,800 | 0 | 9.63 / 13.39 / 122.52 | 1 / 23 | 0.446 | Pass |
| 1 | 64 | 100 | 2,000 / 2,000 | 0 | 8.30 / 10.32 / 12.07 | 1 / 1 | 0.077 | Pass |
| 1 | 64 | 150 | 3,000 / 3,000 | 0 | 7.06 / 8.99 / 10.69 | 1 / 1 | 0.059 | Pass |
| 1 | 32 | 150 | 2,940 / 3,000 | 60 | 6.80 / 12.04 / 318.25 | 1 / 31 | 0.145 | Invalid pacing |
| 1 | 32 | 150 (retry) | 2,997 / 3,000 | 2 | 7.18 / 57.72 / 160.08 | 2 / 19 | 5.679 | Pass |
| 0.5 | 256 | 25 | 498 / 500 | 2 | 20.12 / 161.50 / 296.00 | 3 / 8 | 105.858 | Repeated queue bursts |
| 0.5 | 256 | 35 | 342 / 700 | 358 | 149.73 / 311.23 / 402.09 | 17 / 27 | 291.908 | Invalid pacing |
| 0.5 | 256 | 45 | 898 / 900 | 0 | 18.48 / 186.81 / 203.91 | 7 / 9 | 154.720 | Sustained queue |
| 0.5 | 256 | 25 (retry) | 500 / 500 | 0 | 19.84 / 23.51 / 58.39 | 1 / 1 | 0.130 | Pass |

E2E percentiles include all successful replies, including late replies.
Queue depth is measured after enqueue. Queue wait percentiles use node
records joined to the runner's requests by ID.

### Reproduce the pilot

Prepare Deep1M through `select` with the 256-dimensional index and make
the local Docker image available. The archived `scenario.yaml` pins the
same Linux ARM64 image ID used for SIFT1M and GloVe-100,
`sha256:e241d373a4470328e6d54c98299108eb86cfeb0b9dd8ebd7352b2b77c543736e`.
Run these commands from the repository root.
[Dataset setup](../dataset-setup.md#calibration-and-all-three-datasets) ·
[Scenario YAML](../../configs/experiments/deep1m-pilot.yaml)

```bash
pilot=configs/experiments/deep1m-pilot.yaml
.venv/bin/python scripts/run_scenario.py "$pilot" \
  --arm nprobe-256 --arm nprobe-128 --arm nprobe-64 --arm nprobe-32
.venv/bin/python scripts/run_scenario.py "$pilot" --arm nprobe-32
.venv/bin/python scripts/run_scenario.py "$pilot" --arm nprobe-256-half-cpu
.venv/bin/python scripts/run_scenario.py "$pilot" --arm nprobe-256-half-cpu-at-25
.venv/bin/python scripts/run_scenario.py "$pilot" --arm nprobe-512
```

The local archive at `runs/deep1m-pilot-20261126/` has a `README.md` with
the session folders for the [log viewer](../../viewer/run-log-viewer-v2.html).
Each launch retains its resolved configuration, service manifests and
raw logs. The runner configs record the index and query split IDs.

## Formal experiments

Use the pilot's index, query split, image, and pacing settings. Strong
replicas have 1 CPU and the weak replica has 0.5 CPU. Keep one search
worker, one FAISS thread, one BLAS thread, 32 waiting slots per replica,
and the 275-send rolling cap. Scale Out and Weak Node fix `nprobe=256`
and retain the pilot's 11.7552 ms local health budget.

### Probe Shift

Run this experiment first, with up to three attempts. Stop the suite
if all three attempts miss the criteria. Use three 1-CPU
replicas, round robin, and a single adaptive arm. After the 20 s warm-up
at 24 aggregate rps, run `60:16,120:16,180:24,60:28` (rps:seconds).
The peak gives about 60 rps per replica, between the tested stable and
saturated rates at probe 512. Accept a valid block that holds 512 at low
load, steps down as load rises, holds a lower probe during the final 10 s
at peak, and recovers at least one step after load falls.

Start at 512 with candidates `[64, 128, 256, 512]` and the
`weighted-pressure-v1` health score. Use a 32 ms local budget, informed
by the 19.90 ms warm-up p95 at probe 512. Evaluate a 2 s window every
0.5 s with at least 20 outcomes. Step down below 55, or at 512 after two
fresh scores below 68. Step up above 82 at at most 30 arrivals/s per
replica with zero window failures. Use 3 s and 10 s cooldowns respectively.
[Scenario](../../configs/experiments/deep1m-probe-shift.yaml) ·
[Controller](../../configs/service-deep1m-health-probe-shift.yaml)

The first block met these criteria and was retained. All three replicas
held 128 at peak, then finished at 256 after a brief second downshift
during recovery. [Results and chart](../validation/deep1m-formal-results.md#probe-shift)

### Scale Out and Weak Node

Run these after a valid Probe Shift result. Rates are cluster totals.
Paired arms use the same schedule and query trace.

| Experiment | Control | Treatment | Warm-up / measurement | Acceptance |
|---|---|---|---|---|
| [Scale Out](../../configs/experiments/deep1m-scale-out.yaml) | One strong replica, round robin | Three strong replicas, round robin | `30:15` / `150:30` | One replica has sustained queue or admission pressure and delivers under 99% in phase. Three deliver at least 99%. |
| [Weak Node](../../configs/experiments/deep1m-weak-node.yaml) | Round robin | Tolerant health P2C | `50:20` / `135:30` | On the same `1 / 1 / 0.5` CPU replicas, health routing reduces the weak replica's assigned share and queue pressure and improves cluster delivery, errors, or tail latency. |

At 150 rps, the three-replica Scale Out arm offers about 50 rps per
replica, below the 85 rps that passed on one replica at probe 256. The
single-replica arm offers 150 rps. In Weak Node, round robin offers the
0.5-CPU replica about 45 rps, where the pilot measured sustained queue
pressure. Run both policies in one block, with a 10 s drain and a proxy
restart between arms. Keep the same search processes.

Use one valid block when it shows the specified evidence. Apply the
[SIFT1M pacing and retry rules](sift1m-experiment-plan.md#execution-and-stop-rule).
For Scale Out, allow one identical repeat if concurrent short queue
bursts across the three-replica arm obscure the stability comparison.
Archive the resolved settings and logs under `runs/` for each block.

Scale Out showed the planned separation across valid arms from two
blocks. Weak Node passed in one paired block.
[Formal results and replay](../validation/deep1m-formal-results.md)
