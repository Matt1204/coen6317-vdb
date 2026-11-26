# SIFT1M capacity pilot

November 24–25, 2026. The pilot measured single-node capacity and checked
whether the shared HTTP path could sustain the corresponding three-node load.

## Configuration

| Component | Settings |
|---|---|
| Dataset and index | SIFT1M, 8,000 evaluation queries, one saved IVF-Flat index with `nlist=1024`, top 10 results |
| Search node | 1 or 2 CPU quota per node, one search worker, one FAISS thread, one BLAS thread, 32 waiting slots |
| Proxy | Round robin, 34 upstream connections per node, 300 ms upstream timeout, 300 ms status polling |
| Load generator | Open loop, 4 processes, at most 512 pending requests per process, 1 s HTTP timeout, query seed `20261121` |
| Validity | Zero generator drops, scheduler lag p95 ≤ 5 ms and p99 ≤ 100 ms in each phase, stable process IDs, complete manifests and request accounting |
| Capacity rule | At least 99% of planned requests complete successfully within their steady-load phase. End-to-end latency runs from planned arrival until the client receives the response. The 250 ms deadline is optional for historical replay. |

## Single-node capacity

One search node behind the proxy. For probes 128 and 256, each reported rate
passed in at least two valid launches. The November 25 checks used 20 s
scouting phases and 30 s confirmation phases. The probe-512 anchors came
from the November 24 tests. Representative samples also passed the current
capacity rule, with 100% in-phase completion at 60 rps and 99.83% at 100 rps.

| Fixed `nprobe` | Offline Recall@10 | 1 CPU (requests/s) | 2 CPUs (requests/s) |
|---:|---:|---:|---:|
| 128 | 99.885% | 250 | 300 |
| 256 | 99.935% | 120 | 125 |
| 512 | 99.940% | 60 | 100 |

At probe 128 and 300 requests/s, successful response p95 was 8.5–28.2 ms
across two 2-CPU launches and 57.1 ms in the 1-CPU launch that passed. At
probe 256, 150 requests/s on 1 CPU and 175 requests/s on 2 CPUs each passed
once and failed once. The table gives conservative rates for planning.

## Three-node HTTP check

Each configuration ran once on local Docker. Rates in the table are totals
for all three replicas. Completed throughput counts successful responses
within the measured phase.

| CPUs per node | Fixed `nprobe` | Offered requests/s | Completed requests/s | Scheduler lag p95 |
|---:|---:|---:|---:|---:|
| 2 | 16 | 600 | 599.8 | 0.49 ms |
| 2 | 16 | 900 | 313.3 | 56.47 ms |
| 2 | 128 | 600 | 383.8 | 2.27 ms |
| 2 | 128 | 900 | 110.1 | 228.59 ms |
| 1 | 128 | 450 | 449.6 | 0.60 ms |
| 1 | 128 | 600 | 432.8 | 1.54 ms |
| 1 | 128 | 750 | 220.7 | 173.57 ms |

The 750 and 900 requests/s phases failed pacing. At 900 requests/s with
probe 16, proxy rejections and upstream timeouts rose while node queue
latency p95 stayed near 1 ms. At 600 requests/s with probe 128, both CPU
configurations met the pacing limits and had substantial upstream failures.

The shared HTTP path can constrain throughput before the nodes reach their
single-node rates. The
[SIFT1M experiment plan](../design/sift1m-experiment-plan.md#locked-settings)
records the resource and traffic limits selected after this pilot.
