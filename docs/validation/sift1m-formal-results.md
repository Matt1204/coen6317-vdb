# SIFT1M experiment results

November 26, 2026. Scale Out, Probe Shift, and Weak Node each passed in one
block at the planned load.

## Shared setup

All three experiments ran on one Apple M3 host with an 8-vCPU, 7.75-GiB
Docker Desktop VM. Each replica held the full SIFT1M IVF-Flat index
(`nlist=1024`) and used one search worker, one FAISS thread, one BLAS
thread, and 32 waiting slots. Standard replicas had a 1 CPU quota. The weak
replica had 0.5 CPU. The proxy had 34 upstream slots per node and a 300 ms
upstream timeout.

The runner used four open-loop processes, a 1 s HTTP timeout, and queries
drawn from the same 8,000 held-out examples with seed `20261121`. All three
experiments passed the 5 ms p95 and 100 ms p99 scheduler-lag gates with zero
generator drops and stable service run IDs. The highest rolling one-second
send counts were 151 in Scale Out, 275 in Probe Shift, and 144 in Weak Node,
within the 275 cap.
Latency is measured from planned arrival to reply receipt. Latency and
Recall@10 summarize successful replies, including those returned after the
phase. In-phase delivery counts only replies received before that phase ended.

## Scale Out

One replica and three replicas ran the same query sequence with round
robin and fixed `nprobe=512`. Each arm warmed up at 30 requests/s for 15 s, then measured at
a constant 150 requests/s for 30 s. [Scale Out configuration](../../configs/experiments/scale-out.yaml)

| Arm | In-phase delivery | Successful replies/s | Failed requests | E2E p50 / p95 / p99, ms | Recall@10 |
|---|---:|---:|---:|---:|---:|
| One node (control) | 3,354 / 4,500 (74.53%) | 111.80 | 1,117 | 265.9 / 293.1 / 300.8 | 99.953% |
| Three nodes (treatment) | 4,483 / 4,500 (99.62%) | 149.43 | 0 | 13.7 / 15.4 / 20.4 | 99.951% |

The single node's queue reached its 32-slot limit. The runner recorded
1,030 proxy slot rejections, 60 upstream timeouts, and 27 node queue
rejections. Three replicas split the load evenly and cleared the 99%
in-phase threshold. Their remaining 17 replies arrived after the window.
The comparison holds for the tested 150 requests/s on this host, with total
search CPU quota rising from 1 to 3.

## Probe Shift

One adaptive arm used three replicas, round robin, and the health-score
controller. It started at 512 with the candidate ladder `[64, 128, 256, 512]` and warmed up
at 24 requests/s for 20 s. The first block met the stop rule.
[Probe Shift configuration](../../configs/experiments/probe-shift.yaml) ·
[Health controller settings](../../configs/service-sift1m-health-probe-shift.yaml)

![Scheduled and actual request rates above the three controller nprobe traces](figures/sift1m-probe-shift.png)

All three nodes stepped from 512 to 256 during the 150 requests/s phase and
held 256 at 210 and 240. They reached 128 about 8.2 s into the 270 requests/s
phase. Every search in the final 10 s of that phase used 128, with 900 requests
per replica. The nodes returned to 256 about 1.2 s after traffic fell to
90 requests/s and held it through the measurement window. Controller timestamps
were aligned to the runner clock using matching request IDs. Node search logs
confirmed the probe used for every successful reply.

| Cluster load | In-phase delivery | E2E p50 / p95 / p99, ms | Recall@10 |
|---|---:|---:|---:|
| 90 requests/s for 16 s | 1,439 / 1,440 | 12.31 / 14.18 / 16.25 | 99.938% |
| 150 requests/s for 16 s | 2,399 / 2,400 | 13.37 / 15.69 / 79.79 | 99.971% |
| 210 requests/s for 18 s | 3,779 / 3,780 | 9.10 / 10.96 / 48.99 | 99.931% |
| 240 requests/s for 20 s | 4,798 / 4,800 | 9.14 / 10.81 / 12.78 | 99.952% |
| 270 requests/s for 24 s | 6,478 / 6,480 | 7.53 / 13.31 / 80.35 | 99.917% |
| 90 requests/s for 22 s | 1,980 / 1,980 | 8.90 / 9.99 / 11.84 | 99.924% |

All 20,880 requests eventually returned successfully. Peak in-phase
delivery was 99.97% at 270 requests/s.

## Weak Node

Two 1-CPU replicas and one 0.5-CPU replica (node-3) used fixed `nprobe=512`.
Each arm warmed up at 50 requests/s for 20 s, then measured at a constant
135 requests/s for 30 s. The paired block used the same search processes
and query trace. Tolerant health P2C ran first. Traffic drained for 10 s
before the proxy restarted with round robin. [Weak Node configuration](../../configs/experiments/weak-node.yaml)

| Measurement | Round robin (control) | Tolerant health P2C (treatment) |
|---|---:|---:|
| Proxy assignments to nodes 1 / 2 / 3 | 1,350 / 1,350 / 1,350 | 1,447 / 1,538 / 1,065 |
| Weak node share | 33.33% | 26.30% |
| Weak node queue depth after enqueue, p95 | 16 | 1 |
| Weak node queue wait, p95 | 298.32 ms | 12.59 ms |
| In-phase delivery | 3,111 / 4,050 (76.81%) | 4,049 / 4,050 (99.98%) |
| Successful replies/s in phase | 103.70 | 134.97 |
| Upstream timeouts | 930 | 0 |
| E2E p50 / p95 / p99, ms | 23.10 / 304.42 / 419.87 | 13.83 / 22.76 / 59.82 |
| Recall@10 | 99.968% | 99.956% |

The proxy assigned 853 of the 930 round-robin timeouts to the weak node.
Under health routing, all 4,050 requests ultimately succeeded. The proxy
logged a health-score preference for 2,196 treatment requests. The
round-robin warm-up recorded two transport errors. The comparison covers
the complete routing policies in one paired block at 135 requests/s.

Assignment counts use the proxy's request IDs, including those that
subsequently timed out. Queue percentiles use the nearest rank of the
matched node request records that contain a queue measurement.

## Reproduce

Prepare SIFT1M through `select`, then build once and run from the
repository root. [Dataset preparation](../dataset-setup.md) ·
[SIFT1M experiment plan](../design/sift1m-experiment-plan.md)

```bash
docker build -t coen6317-vdb:local -f deploy/Dockerfile .
.venv/bin/python scripts/run_scenario.py configs/experiments/scale-out.yaml --blocks 1
.venv/bin/python scripts/run_scenario.py configs/experiments/probe-shift.yaml --blocks 1
.venv/bin/python scripts/run_scenario.py configs/experiments/weak-node.yaml --blocks 1
```

The recorded Linux ARM64 image ID was
`sha256:e241d373a4470328e6d54c98299108eb86cfeb0b9dd8ebd7352b2b77c543736e`.
To reuse it on the original host, pass the archived `scenario.yaml` to
`run_scenario.py`. Each run includes its resolved settings, asset
identifiers, manifests, and raw request records.

The runner validated the index ID
`sha256:71ae3cbda4c7e25ba7ba86f98c64f14c9286c09075878870e11febbc66d36d9f`
and query split ID
`sha256:f2907c6eb3b664fb2c3e916914f116109407b3dc5a4585026b37996a7783434d`.

The local archive is `runs/sift1m-formal-20261126/`. Open the relevant arm
folder for Scale Out and Probe Shift, or the shared `block-01/` folder for
Weak Node, in the [run log viewer](../../viewer/run-log-viewer-v2.html). Use the
adaptive arm's `runner/` directory to regenerate the figure.

```bash
.venv/bin/python -m pip install -e '.[report]'
probe_run=runs/sift1m-formal-20261126/probe-shift-20261126-171554-o6rn30st
.venv/bin/python scripts/plot_experiment.py probe-steps sift1m-probe-shift.png \
  --run 'SIFT1M Probe Shift' "$probe_run/block-01/adaptive/runner"
```
