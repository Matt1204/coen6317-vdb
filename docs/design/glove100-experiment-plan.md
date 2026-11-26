# GloVe-100 experiment plan

Repeat the three SIFT1M experiments on one host using the saved GloVe-100
IVF-Flat index (`nlist=1024`), 8,000 held-out queries, and top-10 ground truth.
Use the first formal block as the online check. At `nprobe=512`, same-host
Docker calibration measured FAISS p50/p95 of 6.67/8.88 ms for GloVe-100 and
7.34/9.41 ms for SIFT1M. [Calibration data](../validation/stage-1-calibration-memo.md)

Scale Out passed in one block. Probe Shift met its controller criteria
in the third block. Weak Node met its routing criteria in the second block.
[Results and replay](../validation/glove100-formal-results.md)

## Shared setup

Reuse the [SIFT1M settings](sift1m-experiment-plan.md#locked-settings) with the
GloVe-100 index, query split, and calibrated probe selection. Each replica
uses one search worker, one FAISS thread, one BLAS thread, and 32 waiting slots.
Strong and weak CPU quotas are 1 and 0.5. Use a 10 ms local health budget
and a 2 s window. Fixed arms use probe 512. The health controller starts at
512 and uses `[64, 128, 256, 512]` with the SIFT1M cooldowns and
[tuned GloVe-100 thresholds](../../configs/service-glove100-health-probe-shift.yaml).
Keep four open-loop runner processes, seed `20261121`, and a cap of **275
aggregate send starts per rolling second**.

## Workloads

Rates are cluster totals in `rps:seconds`. Paired arms use the same traffic
schedule and query order.

| Experiment | Control | Treatment | Warm-up / measurement | Evidence |
|---|---|---|---|---|
| [**Scale Out**](../../configs/experiments/glove100-scale-out.yaml) | One strong replica, round robin | Three strong replicas, round robin | `30:15` / `150:30` | The single replica shows queue buildup or admission pressure and delivers under 99% within the phase. Three replicas deliver at least 99%. |
| [**Probe Shift**](../../configs/experiments/glove100-probe-shift.yaml) | — | Three strong replicas, round robin, health controller | `24:20` / `75:16,150:16,210:24,60:22` | Per-node probes step down as load rises and recover as load falls. Target 512 → 256 → 128 and report the lowest probe held in the final 10 s at peak load. |
| [**Weak Node**](../../configs/experiments/glove100-weak-node.yaml) | Round robin | Tolerant health P2C | `50:20` / `180:30` | On the same `1 / 1 / 0.5` CPU replicas, health routing reduces the weak node's assigned share and queue pressure and improves cluster delivery, errors, or tail latency. |

Weak Node runs both arms in one block. Drain traffic for 10 s and restart the
proxy between arms while keeping the same search processes. The first block
used the SIFT1M rate of 135 rps, where both policies delivered 99.98% in phase.

## Run and report

1. Version the GloVe-100 scenario and node YAMLs based on the
   [SIFT1M scenarios](../../configs/experiments/). Verify the index, split, and
   selection, then use one Docker image ID throughout.
   [Runbook](../runbook.md#versioned-scenarios)
2. Start with one block per experiment and stop when its evidence is present.
   Apply the [same validity gates and retry limits](sift1m-experiment-plan.md#execution-and-stop-rule).
   Keep the first valid paired block at the original settings. Probe Shift
   allows three tuning attempts and keeps the valid block with the clearest
   per-node steps and recovery. Use runner, queue, and controller logs to
   guide tuning.
3. Archive the retained blocks with their resolved configs and raw logs under
   `runs/`. Report per-phase delivery, Recall@10, end-to-end p50/p95/p99,
   and failures. Plot scheduled and actual rps above each node's probe steps
   on a common time axis and verify the probes against the search logs.
   The calibrated Recall@10 drop from 512 to 128 is about 3.47 percentage
   points on GloVe-100.
