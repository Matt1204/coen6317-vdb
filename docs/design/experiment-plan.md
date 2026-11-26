# SIFT1M experiment plan

Use a single host and the same saved SIFT1M IVF-Flat index (`nlist=1024`),
8,000 evaluation queries, and top-10 ground truth. All three experiments
passed at their planned loads. [Capacity pilot](../validation/pre-experiment-pilot-memo.md)
· [Results and replay](../validation/sift1m-formal-results.md)

## Locked settings

| Component | Setting |
|---|---|
| Search nodes | Strong node 1 CPU, weak node 0.5 CPU. Each replica loads the full index and uses one search worker, one FAISS thread, one BLAS thread, and 32 waiting slots. |
| Health score | `weighted-pressure-v1`. Node-local queue-plus-search budget of 10 ms and a 2 s window. The score is `100 × (1 − (0.30Q + 0.25L + 0.20A + 0.15D + 0.10E))`. `Q` is queue occupancy, `L` is p95 service time relative to budget, `A` is the oldest waiting or active dispatch age relative to budget, `D` is the late-success fraction, and `E` is the failure fraction. See [component definitions](health-and-control.md#health-score-version-weighted-pressure-v1). |
| Controllers | Fixed or health-based adaptive. The adaptive ladder is `[64, 128, 256, 512]`, starting at 512. Check every 0.5 s with at least 20 outcomes. Step down one level below 55, or after two consecutive fresh scores below 60 at 512 and 256. Step up above 90 with at most 60 arrivals/s per node and zero failures in the window. Down/up cooldowns are 3/10 s. |
| Proxy and runner | 34 upstream slots per node and a 300 ms upstream timeout. Four open-loop runner processes, 512 pending requests per process, a 1 s HTTP timeout, and query seed `20261121`. Measure end-to-end latency from planned arrival to reply. |
| System RPS limit | **275 aggregate send starts in any rolling second** across all four runner processes. All rate labels are cluster totals. Probe Shift schedules a 270 rps peak to leave room within the four workers' integer send budgets. |

## Workloads and evidence

Rates below are written as `rps:seconds`. Within a comparison, both arms
use the same schedule and query order. Warm-ups run separately from
measurement.

| Experiment and variable | Control | Treatment | Schedule and evidence |
|---|---|---|---|
| [Scale Out](../../configs/experiments/scale-out.yaml) changes replica count | One strong node, fixed 512 | Three strong nodes, fixed 512 and round robin | Warm up at `30:15`, then hold **`150:30`**. The comparison succeeds if the single node shows queue buildup or admission pressure and completes under 99% in phase, while three nodes complete at least 99% at the same offered rate. Round robin gives each of the three replicas about 50 rps. |
| [Probe Shift](../../configs/experiments/probe-shift.yaml) varies offered load | — | Three strong nodes, health-based adaptive starting at 512, and round robin | Warm up at `24:20`, then run **`90:16,150:16,210:18,240:20,270:24,90:22`**. Show per-node step changes as demand rises, the lowest probe held during the final 10 s of peak load, and recovery after demand falls. |
| [Weak Node](../../configs/experiments/weak-node.yaml) changes routing policy | Round robin | Tolerant health P2C | Fixed 512 on `1 / 1 / 0.5` CPUs. Warm up at `50:20`, then hold **`135:30`**. Compare the weak node's assigned share and queue depth, along with cluster delivery, errors, and tail latency. Round robin offers the weak node about 45 rps at this load when all nodes have free slots. |

Probe Shift's warm-up offers about 8 rps per node, below the controller's
minimum sample rate of 20 outcomes in 2 s. The rising steps target a visible
sequence from 512 through 256 to 128. Report 64 if a node reaches it.

Produce a two-panel Probe Shift figure with a shared elapsed-time axis. Plot
scheduled cluster rps as steps and actual sends in one-second bins on top.
Plot each node's controller `nprobe` as a step line below, with vertical guides
at the load changes. Align the node decision clocks to the runner using
matched request IDs and verify probe use in the search logs. Use the measured
transitions in the figure and report Recall@10 and delivery by phase.

## Execution and stop rule

1. Build one Docker image and use the same ID throughout the suite. Verify
   the index, query split, and probe selection. Record source, image, and
   host resources with the run.
2. Run the three versioned scenarios with `scripts/run_scenario.py`. A
   block includes all arms in seeded order. Weak Node reuses the search
   processes, drains for 10 s, and restarts the proxy between policies.
   The three first blocks take 5 min 36 s of scheduled traffic, warm-up,
   and drain time.
3. Use one valid block per experiment. Require zero generator drops, scheduler
   lag p95 ≤ 5 ms and p99 ≤ 100 ms, stable process IDs, finished manifests,
   matched query traces for comparisons, and the 275-send cap. Count service
   timeouts and rejections as outcomes. Mark Scale Out complete once both
   arms show the specified separation. Report the result at the chosen rate
   if that separation is absent. For Scale Out, repeat once with identical
   settings only if measurement problems prevent interpretation, then stop
   if the retry remains unusable.
   For Probe Shift and Weak Node, try up to three blocks and adjust only
   the load schedule when needed. Stop Probe Shift when a valid block shows
   the planned probe steps as load rises and recovery when it falls. Stop
   Weak Node when the treatment reduces the weak node's assigned share and
   queue pressure and improves cluster delivery, errors, or tail latency.
   Run one round-robin control per Weak Node block at the same constant
   rate as the treatment.
4. Archive each attempted block with its resolved config and raw logs.
   Report per-phase delivery, Recall@10, end-to-end p50/p95/p99, and failures.

The [runbook](../runbook.md#versioned-scenarios) covers replay and viewer use.
