# GloVe-100 experiment results

The local archive index at `runs/glove100-formal-20261126/README.md` lists
the viewer folders, resolved scenarios, and provenance for all retained
blocks. The archive's `SHA256SUMS` records the file checksums.

## Scale Out

November 26, 2026. Scale Out passed in the first block. The seeded order
ran three replicas first. Both arms used the saved GloVe-100 IVF-Flat
index on one host and reused the Docker image from the SIFT1M run.
[Experiment plan](../design/glove100-experiment-plan.md)

Each replica used 1 CPU, one FAISS thread, one BLAS thread, one search
worker, and a 32-entry waiting queue. Both arms used fixed `nprobe=512`
and round robin. Four open-loop runner processes sent the same query
sequence in both arms, with a 15 s warm-up at 30 rps and a 30 s measurement
at 150 rps. Each arm planned 4,500 measurement requests.

| Arm | In-phase delivery | In-phase replies/s | Failed requests | Queue depth p95 / max | E2E p50 / p95 / p99 (ms) | Recall@10 |
|---|---:|---:|---:|---:|---:|---:|
| One replica | 2,655 / 4,500 (59.00%) | 88.50 | 1,836 | 32 / 32 | 168.0 / 296.4 / 304.7 | 99.816% |
| Three replicas | 4,499 / 4,500 (99.98%) | 149.97 | 0 | 1 / 9 | 13.5 / 22.3 / 133.9 | 99.822% |

The single replica filled its queue. The client recorded 949 proxy slot
rejections, 582 upstream timeouts, and 305 node queue rejections. The
three replicas each served 1,500 requests. One reply arrived after the
phase ended. The three-replica arm passed the 99% in-phase threshold
with the total search CPU quota increased from 1 to 3 on the same host.

Both arms had stable service run IDs, valid pacing, and zero generator
drops. The measured rolling one-second peak was 160 sends, within the
275 cap. Latency measures planned arrival to receipt for successful replies,
including replies received after the phase. Queue depth is measured after
enqueue for node log records matched to measurement requests.

### Reproduce

Prepare GloVe-100 through `select`, then run from the repository root.
[Dataset setup](../dataset-setup.md) · [Scenario YAML](../../configs/experiments/glove100-scale-out.yaml)

```bash
docker build -t coen6317-vdb:local -f deploy/Dockerfile .
.venv/bin/python scripts/run_scenario.py configs/experiments/glove100-scale-out.yaml --blocks 1
```

The recorded image ID was
`sha256:e241d373a4470328e6d54c98299108eb86cfeb0b9dd8ebd7352b2b77c543736e`.
On the original host, pass the archived `scenario.yaml` to replay with
that image. The archive includes the resolved YAMLs, runner and service
logs, and index and split IDs. In the
[log viewer](../../viewer/run-log-viewer-v2.html), open either arm under
`runs/glove100-formal-20261126/glove100-scale-out-20261126-182009-alq_l25t/block-01/`.

## Probe Shift

The third of three attempts produced the clearest probe steps. The first
failed the pacing gates at 240 and 270 rps. The second passed pacing
at a 210 rps peak with one measurement timeout, and the nodes stepped up
and back down during recovery. The retained run used 75 → 150 → 210 → 60 rps.
[Scenario YAML](../../configs/experiments/glove100-probe-shift.yaml) ·
[Controller settings](../../configs/service-glove100-health-probe-shift.yaml)

Three 1-CPU replicas used round robin and the health controller, starting
at probe 512 with a 10 ms local health budget. The tuned controller steps
down below 50, or after two fresh scores below 60 at probe 512 or below
75 at probe 256. Recovery requires a score above 90 with at most 45 arrivals/s
per node and zero failures in the window. Warm-up ran at 24 rps for 20 s.

![GloVe-100 scheduled and actual request rates above the three controller nprobe traces](figures/glove100-probe-shift.png)

All three nodes reached 256 at about 15.2 s and 128 at 18.2–18.7 s.
They held 128 throughout the 210 rps phase. All 2,061 successful replies
from the 2,100 requests scheduled in the final 10 s of that phase used 128.
The nodes stepped back to 256 about 2.24 s after load dropped to 60 rps and
held it for the rest of the run. The chart aligns controller and runner
clocks with matching request IDs, and the search logs confirm the probe used.

| Cluster load | In-phase delivery | Timeouts | E2E p50 / p95 / p99 (ms) | Recall@10 |
|---|---:|---:|---:|---:|
| 75 rps for 16 s | 1,182 / 1,200 | 18 | 13.07 / 30.78 / 244.02 | 99.797% |
| 150 rps for 16 s | 2,399 / 2,400 | 0 | 8.91 / 29.34 / 93.70 | 96.817% |
| 210 rps for 24 s | 4,976 / 5,040 | 63 | 8.64 / 87.91 / 344.14 | 96.385% |
| 60 rps for 22 s | 1,320 / 1,320 | 0 | 10.67 / 14.54 / 19.53 | 98.735% |

The measurement passed the pacing gates with zero generator drops, stable
service run IDs, and a rolling peak of 217 sends/s. The 81 upstream
timeouts occurred in four one-second bins by planned arrival. The run
demonstrates the controller's response with the tuned settings.

### Reproduce Probe Shift

Prepare the same assets and image as for Scale Out. Run the selected
scenario and use the retained arm to regenerate the chart.

```bash
.venv/bin/python scripts/run_scenario.py configs/experiments/glove100-probe-shift.yaml --blocks 1
.venv/bin/python -m pip install -e '.[report]'
probe_arm=runs/glove100-formal-20261126/glove100-probe-shift-20261126-183505-61uq_wl2/block-01/adaptive
.venv/bin/python scripts/plot_experiment.py probe-steps glove100-probe-shift.png \
  --run 'GloVe-100 Probe Shift' "$probe_arm/runner"
```

Open the same adaptive arm in the [log viewer](../../viewer/run-log-viewer-v2.html).
The archive holds the selected run's resolved YAMLs, image ID, and raw logs.

## Weak Node

Both routing policies used the same two 1-CPU replicas and one 0.5-CPU
replica (node-3), with fixed `nprobe=512` and identical query sequences.
Tolerant health P2C ran first in each seeded block. Traffic drained for
10 s before the proxy restarted with round robin. Each arm warmed up at
50 rps for 20 s before a 30 s constant-load measurement.

At 135 rps, health routing reduced the weak node's assigned share from
33.33% to 25.90%. Both policies completed 4,049 of 4,050 requests in phase
and all 4,050 eventually. Weak-node queue-depth p95 was one for both.
The second block raised the offered rate to 180 rps and met the acceptance
criteria. [Weak Node configuration](../../configs/experiments/glove100-weak-node.yaml)

| Measurement at 180 rps | Round robin | Tolerant health P2C |
|---|---:|---:|
| Proxy assignments to nodes 1 / 2 / 3 | 1,800 / 1,800 / 1,800 | 2,166 / 2,031 / 1,203 |
| Weak node share | 33.33% | 22.28% |
| Weak node queue depth after enqueue, p95 | 20 | 2 |
| Weak node queue wait, p95 | 298.66 ms | 61.64 ms |
| In-phase delivery | 3,865 / 5,400 (71.57%) | 5,394 / 5,400 (99.89%) |
| In-phase replies/s | 128.83 | 179.80 |
| Upstream timeouts | 1,519 | 3 |
| E2E p50 / p95 / p99 (ms) | 16.47 / 302.31 / 345.69 | 16.99 / 70.00 / 142.38 |
| Recall@10 | 99.817% | 99.813% |

The proxy assigned 1,375 of the 1,519 round-robin timeouts to node-3.
Round robin also returned five `proxy_busy` errors. The proxy logged a
health-score preference for 2,385 treatment requests. Both blocks passed
the pacing gates with zero generator drops and stable search-node run IDs.
The highest rolling one-second send count across the blocks was 198.

Assignment shares count requests with a proxy assignment, including those
that subsequently failed. Queue percentiles use nearest rank over the
recorded queue measurements for the matched request IDs.

### Reproduce Weak Node

```bash
.venv/bin/python scripts/run_scenario.py configs/experiments/glove100-weak-node.yaml --blocks 1
```

Set `runner.schedule` to `"135:30"` to repeat the first block. Both
archived scenarios have their resolved settings and raw logs. In the
[log viewer](../../viewer/run-log-viewer-v2.html), open the shared `block-01/` in
`runs/glove100-formal-20261126/glove100-weak-node-20261126-184758-yex2st8r/`
to compare the two policies at 180 rps.
