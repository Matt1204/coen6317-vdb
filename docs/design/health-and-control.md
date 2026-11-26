# Node health and local search control

This module is part of the reusable search node. The proxy consumes `/status`
and decides where to route; the node chooses nprobe at dispatch. All policies
share the same queue, worker, index, preprocessing and instrumentation.

## Accuracy boundary

The user approved a **0.90 mean Recall@10 calibration floor** for development.
Each dataset has its own saved index, saved calibration/evaluation split, measured
probe sweep and selection stage. Adaptive startup requires a complete, checksum-
verified selection belonging to the loaded index/dataset. Configured candidates
must be a subset of the measured passing settings. Initial nprobe must belong.
Index replacement or a new split requires new calibration/selection.

The floor is an average on calibration queries, not a per-query or future-workload
guarantee. The node never computes ground-truth recall online. The runner measures
actual recall again. At the lowest candidate, overload is reported rather than
relaxing the quality floor. Fixed demo nodes can run without a selection; measured
fixed configurations bind to a selection too.

## Health score version weighted-pressure-v1

Let clip(x) constrain x to [0,1]. Let B be the explicitly configured node-local
queue-plus-search budget. The five components are:

| Component | Definition |
|---|---|
| Q | clip(pending queue entries / queue capacity) |
| L | clip(recent successful-search p95 service_ms / B) |
| A | clip(max(oldest live waiting age, active dispatch age) / B) |
| D | successful terminal outcomes exceeding B / eligible terminal outcomes |
| E | failed eligible terminal outcomes / eligible terminal outcomes |

The development hypothesis is:

`H = 100 * (1 - (0.30*Q + 0.25*L + 0.20*A + 0.15*D + 0.10*E))`.

The SIFT1M experiment profiles pin these weights, a 10 ms local budget, and
a 2 s window. The adaptive thresholds are in the
[SIFT1M experiment plan](sift1m-experiment-plan.md#locked-settings).

Weights are configurable, nonnegative and must sum to one. Unready nodes score
zero. Without a health config, score/version/components remain null for backward
compatibility. The API always exposes raw components and the budget as well.

Eligible outcomes include completed searches, search errors, valid-work admission
rejections (queue full/unavailable/stopping/log failure), and cancellation before
search. Malformed queries/media types are excluded from health pressure. Outcomes
are windowed by terminal time; successful latency observations use search-finish
time. Late successful searches after a disconnect are still completed outcomes;
only the client can determine delivery and end-to-end success.

Empty windows contribute zero historical latency/miss/error pressure; their sample
counts are exposed, so an idle score is not evidence of measured performance.
The controller's minimum sample count prevents blind upward moves. Q and A expose
unfinished work hidden by completed-search metrics. Active dispatch age includes
executor scheduling and is not falsely labeled native search time.

This weighted score is a research hypothesis, not a proven optimal routing metric.
Weights and thresholds must be frozen after preliminary service experiments and
compared against simpler alternatives. Redis, if adopted, transports the same
versioned status; it is not part of core search.

## Controller modes

`fixed`: no control timer; initial nprobe is used throughout.

`adaptive` with `algorithm: latency`: use successful-search p95 in the window.
Above upper_ms, descend one candidate; below lower_ms, ascend one candidate;
otherwise hold. Threshold equality holds. This reproduces the documented baseline.

`adaptive` with `algorithm: health`: use the composite health score. The base
rule steps down one candidate below `lower_health` and up one candidate above
`upper_health`.

`sustained_down_health` optionally sets a second threshold for each configured
probe above the floor. Two consecutive checks at the same probe with distinct
health samples, enough outcomes, and both scores below that threshold can step
down after the usual cooldown. Such transitions log `down_trigger: sustained_health`.

Health control also holds a proposed upward move while any eligible failure
remains in the window (`errors_present`); failures must not be mistaken for spare
capacity merely because failed searches provide few successful latency samples.

Both controllers first check minimum samples. Latency uses successful sample
count; health uses eligible terminal outcome count, including failures. A
downward move uses `cooldown_s`; an upward move uses `up_cooldown_s` when set,
or `cooldown_s` otherwise. This permits fast overload protection and slower
quality recovery without coupling the two risks. Only actual setting changes
restart cooldown. Candidate bounds always apply.
When `up_max_qps` is configured, an upward quality move also requires the
recent valid-search arrival rate (`arrival_count / window_s`) to be at or below
that value. Arrival pressure includes work that later waits, fails, or is
cancelled, so a saturated node cannot look idle merely because its completion
rate is capped. This prevents a cheap lower probe from being mistaken for idle
capacity while the node is still serving sustained high traffic. The gate never
blocks a downward overload response.
Windows are `(now-window_s, now]`, retain observations from older settings and
are not cleared after a change. The health/latency status window in adaptive mode
is controller.window_s; fixed nodes use status_window_s.

Ticks begin interval_s after readiness, use actual time, and skip missed ticks.
When health is configured, one sampler updates the score and its inputs every
`health_header_refresh_s` seconds (default `0.1`). At each tick, the controller
reads the latest sample. Latency control uses its latency window and health
control uses its score and outcome window. A latency controller on a node
without health takes a fresh snapshot at each tick.
Each search snapshots nprobe at dispatch; a later tick cannot change in-flight
work. Every decision, including holds, is written to control.jsonl with inputs,
old/new settings, reason, timing and whether admission was open. The log records
the sample's `status_sequence` and window bounds alongside the decision time.
Fixed runs leave that file empty. `/status` includes policy_version, last_control_reason and
overload_at_floor. These are observations, not admission guarantees.

## Development configuration generation

`scripts/generate_service_configs.py` generates fixed, latency and health node
configs from a completed selection. It starts at the lowest qualifying nprobe.
Initial local budget B is max(10ms, 4 * isolated p95 at that setting). This
headroom rule is a documented starting assumption, not an end-to-end SLO.

Generated controller settings: window 2s, interval 0.5s, minimum 20 samples,
cooldown 1s. Latency deadband is [B/2, B]; health deadband is [70,90]. Queue capacity
is 32. These parameters are explicit YAML values and can be changed for experiments;
they are not hard-coded into the core. Native thread limits follow offline config.

The profiler uses client time from scheduled arrival through response, reports
scheduler lag, counts every planned request, and keeps failures in on-time success
and all-outcome p95. A null all-outcome p95 with p95_includes_failure=true means
the percentile is infinite due to failures. Local generator capacity failures are
separate from server rejections. Results are development checks, not evidence of
95% on-time success or superiority over other routing/control policies.
