# Search-node handoff validation — 2026-11-15

These are local Windows development results for the reusable node. They establish
artifact correctness, calibration-qualified settings and integration behavior;
they do not establish a final SLO or a performance advantage for adaptive routing.

## Full-data calibration

All three datasets completed preparation, sampled exact-answer verification,
IVF-Flat training, save/reload and full-probe checks, calibration and selection.
Each index has 1,024 clusters, trained on 65,536 rows with seed 20261026 and 20
iterations. GloVe trains from normalized base rows; SIFT/Deep use learning files.
The shared service core performs the measured searches, with four FAISS threads
and one BLAS thread. Raw query vectors use shared preprocessing online/offline.

| Dataset | Base rows / dimensions | Calibration / held-out queries | Lowest passing nprobe | Mean Recall@10 there | Median / p95 search ms there |
|---|---|---|---:|---:|---:|
| SIFT1M | 1,000,000 / 128 | 2,000 / 8,000 | 16 | 92.99% | 1.1204 / 1.7216 |
| Deep1M (CUHK) | 1,000,000 / 256 | 200 / 800 | 16 | 91.10% | 1.9706 / 2.9388 |
| GloVe-100 | 1,183,514 / 100 | 2,000 / 8,000 | 64 | 92.45% | 3.8207 / 5.2702 |

SIFT/Deep candidates are `[16,32,64,128,256,512,1024]`; GloVe candidates are
`[64,128,256,512,1024]`. Every retained setting was measured and meets the
user-approved 0.90 mean calibration Recall@10 floor. No recall interpolation is
used. These are calibration averages, not per-query or evaluation guarantees.

Each sweep covers powers of two from 1 to 1,024, three randomized rounds and 128
unmeasured warm-up queries per setting/round. Persisted records were read back;
coverage must be complete and returned IDs identical across repetitions. Total:
**66,000 SIFT + 6,600 Deep + 66,000 GloVe = 138,600 measured searches**.
The 32 sampled exact-verification queries per dataset belong to calibration.
No held-out queries were used for candidate selection or the HTTP checks.

The timings measure the complete prepared-query core call; they exclude HTTP and
queueing. They are development measurements on the local computer. A short test
run overlapped part of SIFT calibration, and an early traffic check overlapped
part of Deep calibration. GloVe ran without concurrent test/profile workloads.
Do not use these timing tables as controlled cross-dataset performance evidence.
Repeat timing on the designated experiment machine before freezing final budgets.

Full-probe SIFT ID recall is 99.94%, while sampled distance-equivalent exact checks
pass; tied-distance IDs can differ from the supplied answer ordering. No claim of
100% identical ground-truth IDs is made for SIFT.

The adjacent `calibration-*.csv` files preserve every tested setting. Artifact
identities/checksums and compact check results are in `handoff-evidence.json`.
Full stage metadata, execution orders and raw measurements remain under
`assets/derived/<profile>/`, which is gitignored.

## Software verification

**64 tests passed**. Coverage includes metric/preprocessing correctness, artifact
validation, queue overflow, cancellations, errors, logging, two independent HTTP
processes, all dataset adapters, calibration accounting, candidate binding,
controller thresholds/cooldown, failure-aware health control and dispatch-time
policy capture while a live controller changes settings. Changed or incompatible
selection artifacts are rejected before serving.

`pip check` reported no broken dependencies. Python syntax checks passed. The
test run emitted one existing Starlette TestClient/HTTPX deprecation warning;
real-process HTTP tests passed independently of that client.

The final real-data HTTP check sent 32 calibration queries to each dataset's
health-controlled node. **All 96 responses matched the shared offline core** at
the actual applied nprobe, all 96 terminal records were persisted, and all three
run manifests ended complete. These small checks do not replace full calibration.

## Development traffic checks

The final SIFT checks scheduled 20 queries/second for four seconds, 100/second for
six seconds, then 20/second for four seconds. Each mode completed all 760 planned
requests, with no generator-capacity failures or server search errors. Server
counters and persisted terminal records reconcile to 760 in each run.

| Mode | Applied nprobes observed | Actual policy changes | Client scheduler p95 lag |
|---|---|---:|---:|
| Fixed | 16 | 0 | 18.86 ms |
| Latency | 16, 32, 64, 128 | 7, including up/down | 18.61 ms |
| Health | 16, 32 | 2, up/down | 24.11 ms |

The lag is material relative to the 10ms high-phase interarrival period. Artifact
verification also overlapped part of these development checks. Earlier high-load
trials saturated the local generator; their failed/late requests remain in raw
reports and are not used as performance evidence. The final checks establish
mode behavior, bounds and accounting, not sustained offered-load fidelity,
overload recovery guarantees or a fair performance ranking. Controlled profiling
with an adequately provisioned generator remains necessary before final research
comparisons. Full client statistics are preserved in the evidence JSON rather
than selecting only favorable measurements.

## Interpretation and handoff

The weighted health metric and controller deadbands are explicit development
hypotheses. The node enforces the measured candidate bounds and exposes overload
at the minimum setting. It cannot promise the recall floor for each query or
meet a client deadline under arbitrary offered load.

The remaining research work is controlled service profiling, parameter freezing,
proxy/routing integration and final distributed evaluation on held-out queries.
See [handoff](../handoff.md) for ownership, API and artifact-transfer instructions.
