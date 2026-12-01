# Deep1M experiment results

November 26, 2026. All experiments used one host and the saved 256-dimensional
Deep1M IVF-Flat index with 1,024 lists and 800 held-out queries. The Linux
ARM64 Docker image ID was
`sha256:e241d373a4470328e6d54c98299108eb86cfeb0b9dd8ebd7352b2b77c543736e`.
Each replica had one search worker, one FAISS thread, one BLAS thread, and
32 waiting slots. Four open-loop runner processes used seed `20261121`
and a cap of 275 sends per rolling second.
[Experiment plan and pilot](../design/Deep1M-experiment-plan.md)

In-phase delivery counts successful replies received before the request's
scheduled phase ended. End-to-end percentiles measure planned arrival to
client receipt across all successful replies, including late replies.
Queue measurements come from node logs matched by request ID.

## Probe Shift

The first block met the controller criteria. Three 1-CPU replicas used
round robin and the health controller, starting at 512 with candidates
`[64, 128, 256, 512]` and a 32 ms local health budget. Warm-up ran at
24 rps for 20 s. The single adaptive arm used
`60:16,120:16,180:24,60:28` (rps:seconds).
[Scenario](../../configs/experiments/deep1m-probe-shift.yaml) ·
[Controller](../../configs/service-deep1m-health-probe-shift.yaml)

![Deep1M scheduled and actual request rates above the three nprobe traces](figures/deep1m-probe-shift.png)

All replicas held 512 in the initial 60 rps plateau. At 120 rps, they
dropped to 256 at 16.33–16.84 s and to 128 at 22.33–22.34 s. Every
successful reply at 180 rps used 128, including all 1,800 scheduled
requests in the final 10 s. Each node's queue-depth p95 over those 10 s
was one. The chart aligns controller and runner clocks with matching
request IDs. Node request logs confirm the probe used.

When load fell to 60 rps at 56 s, all replicas went back to 256 within
2.34 s. A simultaneous health drop around 64.8 s triggered a temporary
return to 128. All three were back at 256 by 75.34 s and held it through
the end of the measurement at 84 s. The final recovery held 256 for
less than the 10 s cooldown required before another upward step.

| Cluster load | In-phase delivery | Failures | E2E p50 / p95 / p99 (ms) | Recall@10 |
|---|---:|---:|---:|---:|
| 60 rps for 16 s | 958 / 960 (99.79%) | 0 | 25.76 / 32.01 / 53.91 | 100.00% |
| 120 rps for 16 s | 1,917 / 1,920 (99.84%) | 2 | 14.73 / 153.00 / 221.33 | 99.76% |
| 180 rps for 24 s | 4,305 / 4,320 (99.65%) | 14 | 11.72 / 60.27 / 283.24 | 99.63% |
| 60 rps for 28 s | 1,679 / 1,680 (99.94%) | 1 | 14.61 / 18.81 / 131.42 | 99.79% |

Pacing passed with zero generator drops and a peak of 211 rolling sends.
The 120 rps plateau had two client transport errors without proxy records.
The other 15 failures were proxy upstream timeouts. Both service and
runner manifests were complete and process IDs stayed stable.

## Scale Out

Both blocks used round robin, 1 CPU per replica, fixed `nprobe=256`,
and the same query trace. Each arm warmed up at 30 rps for 15 s and
measured 150 rps for 30 s. The three-replica arm ran first in both
blocks. [Scenario](../../configs/experiments/deep1m-scale-out.yaml)

| Block and arm | In-phase delivery | In-phase replies/s | Failures | Queue depth p95 / max | E2E p50 / p95 / p99 (ms) | Pacing |
|---|---:|---:|---:|---:|---:|---|
| First, one replica | 2,633 / 4,500 (58.51%) | 87.77 | 1,850 | 22 / 32 | 183.34 / 247.20 / 293.95 | Pass |
| First, three replicas | 4,251 / 4,500 (94.47%) | 141.70 | 247 | 13 / 19 | 19.08 / 290.72 / 368.29 | Pass |
| Repeat, one replica | 2,269 / 4,500 (50.42%) | 75.63 | 2,219 | 26 / 32 | 131.23 / 238.89 / 353.24 | Invalid |
| Repeat, three replicas | 4,496 / 4,500 (99.91%) | 149.87 | 0 | 1 / 5 | 17.28 / 41.99 / 82.00 | Pass |

In the first block the single replica filled its queue, and the proxy
returned 1,732 busy rejections. The three-replica arm's 247 timeouts
occurred in eight one-second bins, with timeouts on all three replicas
and proxy event-loop lag p95 of 103.21 ms in the busiest bin.

The identical repeat reached the 99% target with three replicas. The
single-replica repeat failed the scheduler lag gates (p95/p99 of
6.82/247.62 ms). The valid single-replica arm from the first block and
the valid three-replica arm from the repeat show the planned separation
at 150 rps, using the same trace and image. The comparison spans two
blocks, and neither block met both criteria on its own. Mean Recall@10
was 99.93% and 99.95% in the two selected arms.

## Weak Node

One block passed at 135 rps. Both policies used the same two 1-CPU
replicas and one 0.5-CPU replica (node-3), fixed `nprobe=256`, and the
same query trace. Tolerant health P2C ran first. Traffic drained for 10 s
before the proxy restarted with round robin. Each arm warmed up at
50 rps for 20 s and measured 135 rps for 30 s.
[Scenario](../../configs/experiments/deep1m-weak-node.yaml)

| Measurement | Round robin | Tolerant health P2C |
|---|---:|---:|
| Proxy assignments to nodes 1 / 2 / 3 | 1,350 / 1,350 / 1,350 | 1,583 / 1,550 / 917 |
| Weak replica share | 33.33% | 22.64% |
| Weak replica queue depth after enqueue, p95 | 14 | 2 |
| Weak replica queue wait, p95 | 293.58 ms | 39.89 ms |
| In-phase delivery | 3,549 / 4,050 (87.63%) | 4,048 / 4,050 (99.95%) |
| Upstream timeouts | 490 | 0 |
| E2E p50 / p95 / p99 (ms) | 17.27 / 298.63 / 303.50 | 17.55 / 56.33 / 119.18 |
| Recall@10 | 99.952% | 99.951% |

All 490 round-robin timeouts were assigned to the weak replica. The
treatment logged a health-score preference for 2,115 requests. The
assignment shares include requests that later failed. Both arms passed
pacing with zero generator drops and a peak of 138 rolling sends.

## Reproduce

Prepare Deep1M through `select` and run from the repository root.
[Dataset setup](../dataset-setup.md#calibration-and-all-three-datasets)

```bash
docker build -t coen6317-vdb:local -f deploy/Dockerfile .
for experiment in probe-shift scale-out weak-node; do
  .venv/bin/python scripts/run_scenario.py "configs/experiments/deep1m-${experiment}.yaml" --blocks 1
done
```

To replay with the original image on the same host, pass a retained
launch's `scenario.yaml` instead. The local archive index at
`runs/deep1m-formal-20261126/README.md` lists viewer folders and archived
settings. It includes a checksum file for the archived logs.
[Viewer](../../viewer/run-log-viewer-v2.html) · [Replay instructions](../runbook.md#versioned-scenarios)

To regenerate the chart from the retained Probe Shift block:

```bash
.venv/bin/python -m pip install -e '.[report]'
probe_arm=runs/deep1m-formal-20261126/deep1m-probe-shift-20261126-195942-z766znma/block-01/adaptive
.venv/bin/python scripts/plot_experiment.py probe-steps deep1m-probe-shift.png \
  --run 'Deep1M Probe Shift' "$probe_arm/runner"
```
