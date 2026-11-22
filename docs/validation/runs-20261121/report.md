# Analysis of the three November 21 distributed runs

Reviewed November 22, 2026. Source: `3_scenarios_1121_temporary.zip`.

## Conclusion

These are useful development demonstrations of a functioning distributed search
system. The baseline works, the traffic ramp exposes overload outside the core
search queue, and the weak-node run shows reduced routing to a slower replica.
They do not yet prove that health routing or adaptive search improves performance
over a matched baseline. All three use health_p2c, and their workload and search
settings differ substantially.

## Independently checked results

All latency percentiles below use nearest rank and refer to successful client
requests, measured from their planned arrival. The deadline in these files is
**250 ms**, not 50 ms. Mean recall is conditional on a successful response.

| Scenario | Planned | Successful | Successful within 250 ms | Client p95 | Mean Recall@10 |
|---|---:|---:|---:|---:|---:|
| Baseline | 2,000 | 2,000 (100%) | 1,945 (97.25%) | 204.85 ms | 92.795% |
| Increasing traffic | 5,650 | 3,729 (66%) | 1,610 (28.50%) | 5,173.33 ms | 99.523% |
| Weak node | 2,000 | 1,983 (99.15%) | 595 (29.75%) | 2,495.48 ms | 99.955% |

All twelve proxy/node manifests report complete runs. Request IDs are unique
within each layer; there are no unexplained extra proxy/node IDs. Client elapsed
times match `(finished_s - planned_s) * 1000`. All 7,712 successful responses'
recall values were independently recomputed using their query IDs and returned
neighbors against the local SIFT ground truth with the matching saved split ID:
zero mismatches. All query IDs belong to that split's evaluation set.

All three scenarios use the same saved index, the same container image digest,
and one FAISS thread per node. Docker inspection confirms that baseline and ramp
have three 1-CPU nodes; the weak-node run has 1, 1 and 0.25 CPU respectively.
Thus the unequal *default Compose configuration* noted in the earlier repository
review does not apply to these baseline/ramp runs.

## Baseline

This is a closed-loop run: 24 workers issue 2,000 queries with fixed nprobe=16.
It finishes in roughly 5.4 seconds. All searches complete; 55 miss the deadline.
Nodes receive 719, 624 and 657 requests (35.95%, 31.20%, 32.85%). Routing looks
reasonably balanced for this short run.

Node service p95 is only 0.85–0.91 ms and proxy request p95 is 7.46 ms, whereas
client p95 is 204.85 ms. Per-request client-minus-proxy duration has p95 200.81 ms.
This locates substantial delay outside the recorded proxy interval. Client-side
scheduling/connection work, host-to-container transport and uninstrumented HTTP
handling are possible contributors; the logs do not isolate the cause.
These figures are not obtained by subtracting independent percentiles.

The near-zero scheduling lag is expected in a closed-loop driver: its planned
time is created when a worker is ready. It does not establish that a separately
scheduled arrival stream could be delivered at the same throughput.

## Increasing traffic: a proxy/generator bottleneck

This run uses scheduled arrivals, four client processes, health_p2c routing and
**latency-based local controllers**, starting at nprobe=64 with candidates
[16,32,64]. It does not test the local composite-health controller.

| Scheduled rate | Phase length | Planned | Successful | Within 250 ms | Successful client p95 |
|---|---:|---:|---:|---:|---:|
| 60/s | 1 s | 60 | 60 | 100% | 20.61 ms |
| 120/s | 1 s | 120 | 120 | 100% | 9.93 ms |
| 240/s | 1 s | 240 | 240 | 100% | 7.90 ms |
| 480/s | 1 s | 480 | 480 | 100% | 6.07 ms |
| 800/s | 2 s | 1,600 | 1,256 | 39.56% | 1,643.87 ms |
| 1,050/s | 3 s | 3,150 | 1,573 | 2.44% | 5,499.76 ms |

The short phases demonstrate a sharp deterioration between the 480/s and 800/s
steps in this particular ramp. They do not establish sustainable capacity:
the controller window is 2 seconds, so the 1-second phases are shorter than its
measurement window, and later phases inherit outstanding work from earlier ones.
There is no explicit low-load recovery phase.

Accounting is exact:

`5,650 planned = 1,430 generator-capacity misses + 481 proxy_busy + 10 upstream_timeout + 3,729 successful searches`.

The generator never sends the 1,430 capacity misses. Its final-phase p95
scheduling lag reaches 411.03 ms. Consequently the final phase is not a faithful
1,050 requests/second arrival stream at the proxy.

All 481 HTTP 503 responses are **proxy_busy**, not node queue_full. Every one was
selected while that node's proxy in-flight count was at its 128-request cap.
In **472 of 481 cases (98.13%)**, a different node in the recorded eligible view
had a free proxy slot. Of the rejected selections, 340 used higher_health and
141 used sampled_first. The proxy chooses a node before checking its slot cap;
the current policy can therefore reject work while another node has room.
Consider excluding full nodes before sampling, with the resulting admission
policy explicitly documented and tested. This is a potential improvement,
not proof that all 472 requests would have met their deadlines if rerouted.

The ten timeouts last approximately two seconds upstream, have no response
headers and no matching node application request record. This is consistent
with failure before the node's search handler recorded them; it is not evidence
of ten slow FAISS searches. Transport/HTTP instrumentation is needed to locate
the exact delay.

All 3,729 node requests complete, with no node queue rejection or search error.
Their per-node service p95 is 3.43–3.87 ms, while successful proxy p95 is
1,055.48 ms and client p95 is 5,173.33 ms. The visible bottleneck is substantially
outside the measured node queue-plus-search interval. Lowering nprobe alone
cannot be assumed to fix this bottleneck.

Node 1 changes 64 → 32 → 64; nodes 2 and 3 never change. Only 33 successful
responses (0.885%) use nprobe=32, and none use 16. This verifies controller
execution, but provides little evidence of a system-wide adaptation benefit.
Control tick delays remain below 11.5 ms in the recorded samples, so these logs
do not show a broadly stalled controller timer.

## Weak node

This run is closed-loop with 96 workers and fixed nprobe=256 on all nodes. Node 3
has 0.25 CPU while nodes 1 and 2 each have 1 CPU. It changes both concurrency and
search effort relative to the baseline, so the latency difference cannot be
attributed solely to the weak CPU limit.

| Node | Routed requests | Share | Successful | Queue-full rejections | Service p95 |
|---|---:|---:|---:|---:|---:|
| Node 1 | 825 | 41.25% | 825 | 0 | 103.51 ms |
| Node 2 | 765 | 38.25% | 765 | 0 | 99.83 ms |
| Node 3 | 410 | 20.50% | 393 | 17 | 612.65 ms |

The proxy sends less traffic to the weak replica, which nevertheless has roughly
six times the service p95 of the other nodes. Its queue p95 is 600.98 ms and
search p95 is 79.25 ms; these observations are consistent with CPU-limited service
and accumulated queued work, although actual CPU-throttling time is not recorded and
their independent percentiles must not be added together. All 17 rejections are
actual queue_full errors on node 3.

Health directly decides 985 of 2,000 routes (49.25%), compared with 73 of 2,000
(3.65%) in the normal baseline. That supports the claim that the router reacts
to differing node conditions. Without a round-robin run under identical weak-node
conditions, it does not quantify a health-routing improvement.

The high successful-query recall comes from nprobe=256. It does not compensate
for the fact that only 29.75% of all requests succeed within 250 ms.

## Reporting corrections and limits

1. Correct the ramp description: `scenario.json` says it shows a queue-full
   bottleneck, but the raw errors show proxy-slot saturation and generator loss.
2. The saved `client_ms_p95_all_outcomes` excludes rows without elapsed time,
   notably the ramp's 1,430 unsent requests, and treats HTTP errors as finite
   response durations. It is not a failure-inclusive successful-completion
   percentile. If failed requests count as infinite completion time, ramp p95 is
   infinite and weak-node p95 is 2,612.80 ms (rather than the saved 2,487.58 ms).
   Response-duration percentiles are still useful if labeled precisely. Keep
   on-time success over every planned request as the primary reliability metric.
3. The ramp and weak-node examples were explicitly selected from three attempts.
   This is acceptable for an illustrative demo, but final quantitative results
   must include all prespecified repetitions, including unfavorable outcomes.
4. The archive has no matched round-robin comparison and no matched fixed/adaptive
   pair. Its three different configurations cannot establish causal superiority.
5. Only SIFT1M is represented; Deep1M and GloVe-100 remain necessary for the full
   project evaluation. These runs use evaluation queries during development
   selection; freeze tuning and report this exposure before making final claims.
6. Image digests, settings and query identities are recorded, but source revisions
   are null and the runner source is not in the ZIP. Preserve the exact runner
   revision, configuration and effective resource limits for reproducibility.

## Recommended next experiments

- Investigate client/proxy/transport overhead with per-request timing and a
  sufficiently provisioned generator; do not tune FAISS based solely on client
  latency while node service times remain low.
- Test capacity-aware admission against the existing proxy behavior, including
  full selected nodes, timeouts, cancellation and request accounting.
- Run round_robin and health_p2c on the **same** arrival trace, index, nprobe,
  CPU limits and query sequence for both equal-node and weak-node topologies.
- Separately compare fixed and adaptive local search under identical routing,
  with sustained low/high/recovery phases long enough to observe multiple windows
  and cooldowns. Report actual nprobe usage and all outcomes.
- Repeat prespecified trials across all three datasets, reporting variation,
  deadline success, successful/on-time recall and generator fidelity.

Machine-readable recalculations and reconciliation checks are in `audit.json`.
The original archive and repository were not modified.
