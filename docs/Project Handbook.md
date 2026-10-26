# SLO-Aware Adaptive Vector Search

**A teammate-facing project and implementation handbook**  
COEN 6317 — Cloud Vector Databases for AI | Three-person team | Professor-approved topic  
**Scope:** SIFT1M, GloVe-100, Deep1M (three dataset families, confirmed by professor)  
**Status:** Engineering plan; numerical performance targets and controller parameters require measurement.

> **Read this first.** We are not building a general-purpose vector database or a chatbot. We are building an experimental vector-search service that changes how hard it searches depending on how busy it is. The central question is whether changing the IVF `nprobe` parameter can protect tail latency while preserving useful nearest-neighbor accuracy better than keeping `nprobe` fixed. The project is successful if we implement, measure, and explain the trade-offs rigorously—even if adaptation does not outperform a carefully tuned fixed setting.

## How to use this handbook

Read Sections 1–7 together before splitting tasks. They explain what we are proposing, why it is interesting, and what happens during a request. Sections 8–13 explain how we will build and test the system. Sections 14–18 turn that design into team responsibilities and deliverables. Appendices provide code, configurations, equations, and meeting checklists. Code examples are a starting reference, not a claim that the final application has already been tested.

**Decision labels:** **Confirmed** = agreed project scope or professor confirmation; **proposed** = starting design that the team should test; **calibrate** = choose after measurements. Our targets of p95 ≤ 50 ms and Recall@10 ≥ 90% are **provisional research targets**, not guaranteed capabilities.

---

# Part I — Understanding Our Project

## 1. Project Overview — What Are We Proposing?

### The problem in one minute

Suppose our service holds one million vectors representing images or words. A client submits a query vector and wants the ten nearest matches. Searching every vector is accurate but expensive. FAISS's IVF index makes search faster by grouping vectors into clusters and examining only some clusters for each query. The parameter `nprobe` determines how many clusters we inspect.

A service configured with `nprobe=32` searches 32 clusters on **every** request. That may be sensible with little traffic, but under a sudden burst of requests the same work per request can increase queueing and p95 latency. Reducing `nprobe` may make each search cheaper, but risks missing true neighbors. The opposite problem occurs at light load: a permanently low `nprobe` may waste available latency budget and deliver worse accuracy than necessary.

**Our proposal:** measure recent response latency, adjust `nprobe` for subsequent queries, and never intentionally go below a minimum setting established through offline recall calibration. Then compare this adaptive service against fixed-parameter services under identical workloads.

### Research question and hypothesis

**Question:** Under changing workloads, can adaptive IVF search improve the recall–latency trade-off and reduce latency-SLO violations compared with fixed `nprobe` configurations?

**Hypothesis:** Adaptation may increase recall when there is spare capacity and reduce latency during bursts, especially compared with poorly matched fixed settings. It may not outperform a well-tuned fixed setting under stable traffic. Under severe overload, even the lowest recall-safe `nprobe` may miss the latency target.

### What is novel in our implementation?

FAISS already implements IVF; simply calling FAISS is not our contribution. Our work is the **closed-loop search policy**: offline quality calibration, latency feedback, bounded parameter selection, stability controls, instrumentation, and controlled comparison against fixed baselines. We must demonstrate what the controller does and why it helps or fails. We do **not** claim to invent IVF or a new nearest-neighbor algorithm.

### What we will deliver

1. A reproducible IVF-Flat indexing and exact-ground-truth pipeline for three approved dataset families.
2. A search service with configurable fixed and adaptive `nprobe` modes.
3. A controller that observes recent latency and selects safe search effort.
4. A repeatable workload generator, measurements, plots, and comparative experiments.
5. Source code, setup instructions, an ACM-format final report, and a presentation.

**Out of scope for the MVP:** LLMs/RAG, vector caching, distributed sharding, Kubernetes, real cloud autoscaling, training embedding models, and building a vector database engine from scratch.

**Acceptance check:** Every teammate can explain the research question, the controlled variable (`nprobe`), the two competing objectives (latency and recall), and the fixed baselines in under two minutes.

## 2. What Happens During a Vector Search?

Imagine a query asks for the ten closest image descriptors. The client sends an array of numbers; the service validates its length and values; FAISS returns IDs and distances. In our project, the interesting decision is **how many IVF clusters to examine before selecting the ten results**.

### Follow one query

1. The dataset contains vectors of dimension `d` (SIFT1M uses `d=128`).
2. The index has already been trained and populated. We do **not** run K-means for every request.
3. The request provides query vector `q` and `k=10`.
4. The service obtains a **snapshot** of the current `nprobe` setting.
5. FAISS finds the nearest IVF centroids, scans the corresponding inverted lists, and returns candidate neighbors.
6. FAISS selects the best `k` candidates and returns IDs and distances.
7. The service records search time, request time, result count, and the `nprobe` actually used.
8. Separately, the controller reads aggregated latency measurements and may update `nprobe` for **future** requests.

A client does not need to know IVF to use `/search`; the client only needs a vector in the correct format. The controller does not modify the dataset or retrain the index as traffic changes.

### What does “correct” mean?

An **exact** nearest-neighbor index searches all relevant vectors and produces a reference top-10 set. IVF is **approximate**: it may return a different set because it did not inspect all clusters. We compare the sets using Recall@10. For instance, if IVF returns eight of the exact top ten, Recall@10 is `8/10 = 80%` for that query.

### Distance metric matters

L2 distance ranks vectors by Euclidean proximity; inner product ranks by dot product. Cosine similarity is often implemented by normalizing vectors and using inner product. These are **not interchangeable without deliberate preprocessing**. The exact reference, IVF index, and reported distances must all use the same metric and normalization policy for each dataset. Do not assume all three datasets should be normalized identically.

**Acceptance check:** A teammate can trace a request from input to result and identify where `nprobe` is read, where latency is recorded, and why exact search is needed for evaluation but not every production request.

## 3. How Does IVF Work in Our Project?

### Building the index happens before serving

IVF means *Inverted File*. During training, K-means learns `nlist` centroids. When we add vectors, each vector is assigned to a centroid's inverted list. At query time, FAISS finds the nearest centroids and searches `nprobe` lists. We choose **IVF-Flat** so vectors within lists remain uncompressed; this keeps the experiment focused on cluster probing rather than product-quantization distortion.

**Index-building sequence:** choose metric → choose `nlist` → sample representative training vectors → train coarse centroids → add database vectors → persist index and metadata → benchmark recall across `nprobe` values.

### Worked example: eight points, two clusters

Assume a tiny two-dimensional database. K-means groups points near `(0,0)` into cluster A and points near `(10,10)` into cluster B. A query at `(4.9,4.9)` might have a true neighbor near the boundary assigned to cluster B, even if centroid A is marginally closer. With `nprobe=1`, we only search A and can miss that neighbor. With `nprobe=2`, we search both A and B, increasing the chance of finding it but examining more points. Real datasets have many more vectors and clusters, but the trade-off is the same.

### Three knobs with different roles

| Parameter | When chosen | Effect | Our plan |
|---|---|---|---|
| `nlist` | Index construction/training | Number of coarse partitions; affects list sizes and centroid selection | Tune offline; keep fixed within a comparison |
| `nprobe` | Search time | Number of partitions searched | **Our adaptive control variable** |
| `k` | Query | Number of neighbors returned | Use `k=10` for core evaluation |

Increasing `nprobe` generally improves recall for a fixed IVF index, but measured end-to-end latency is not guaranteed to increase smoothly: caching, contention, scheduling, and queueing can complicate results. The controller must use actual measurements.

### Computational intuition, not a promise

For balanced lists, a rough per-query work model is `O(nlist × d + nprobe × (N/nlist) × d)` for centroid selection plus scanning candidates, excluding implementation-specific optimizations and top-k costs. The lists are not perfectly balanced. IVF training, adding vectors, and loading the index are separate from steady-state query latency. We will measure these costs instead of using the rough formula as a performance prediction.

### What we actually implement

A dataset loader; an `IndexIVFFlat` builder; an exact `IndexFlatL2` or `IndexFlatIP` reference; a search wrapper accepting `(query, k, nprobe)`; and a calibration script that sweeps `nprobe` values. Start with a SIFT subset to confirm that recall and latency change with probing before adding the API.

**Acceptance check:** For a small dataset, the script can train, add, save, reload, and query IVF; it can also calculate Recall@10 against an exact index. The experiment outputs a table of `nprobe`, recall, and latency—not fabricated expected values.

## 4. Where Does the Problem Appear?

### Scenario A: spare capacity

Imagine p95 latency is comfortably below 50 ms with `nprobe=8`. If calibration shows that `nprobe=16` produces better recall, increasing search effort may improve user-visible result quality while staying within budget. A fixed low setting never takes that opportunity.

### Scenario B: a traffic spike

Traffic increases. Requests wait longer for CPU, and end-to-end p95 rises. If the controller sees sustained latency above its high threshold, it reduces `nprobe` one step at a time, **but not below the recall-safe floor**. This reduces search work per request; whether it improves p95 depends on where the bottleneck lies.

### Scenario C: overload at the accuracy floor

Suppose `nprobe=8` is the smallest setting that passes our validation recall threshold, and the service still exceeds 50 ms at `nprobe=8`. The controller **must not drop to `nprobe=4` just to make a graph look better**. It reports the overloaded state and missed SLO. The system has reached its feasible operating boundary.

### Scenario D: stable traffic

A carefully tuned fixed `nprobe` may perform just as well, with less controller complexity. We must include this baseline and report it fairly.

### Scenario E: the workload changes in meaning, not just rate

Calibration recall is an average over representative validation queries. A new query distribution could have worse recall at the same `nprobe`. Latency-only control cannot detect this automatically. We will measure held-out recall and, optionally, distribution-shift behavior to identify this limitation.

**Acceptance check:** Our evaluation includes at least one case where adaptation plausibly helps and at least one case where it may not; the report explains both without claiming guaranteed improvement.

---

# Part II — What We Will Build

## 5. Our Complete System Architecture

```mermaid
flowchart LR
    W[Workload generator / client] -->|POST /search| A[FastAPI service]
    A -->|query + nprobe snapshot| S[FAISS IVF-Flat search]
    S -->|IDs + distances| A
    A -->|response| W
    A -->|latency, errors, nprobe| M[Metrics collector]
    M -->|window summary| C[Adaptive controller]
    R[Offline recall calibration] -->|safe parameter range| C
    C -->|next nprobe setting| A
    M --> E[Experiment logs and plots]
    W --> E
```

### Important separation: offline versus online

**Offline (before experiments):** load data, build index, compute exact ground truth, calibrate recall by `nprobe`, select the safe floor, and choose fixed baselines. **Online (during experiments):** receive requests, search with current `nprobe`, record metrics, periodically update `nprobe`, and save traces. The controller does **not** run exact search on every request; doing so would defeat the purpose of ANN search.

### Component contracts

| Component | Receives | Produces | Owner candidate |
|---|---|---|---|
| Dataset/index pipeline | Raw vectors, metric, `nlist` | Saved FAISS index, metadata, ground truth | Member 1 |
| Search wrapper | Query, `k`, `nprobe` | IDs, distances, FAISS time | Members 1 + 2 |
| API | JSON query | JSON result or clear validation error | Member 2 |
| Metrics collector | Request timestamps and status | Window p50/p95, QPS, error counts | Member 2 |
| Controller | Window metrics, safe bounds | Next `nprobe`, reason, state | Member 3 |
| Experiment harness | Scenario and configuration | Raw traces, plots, summary | Members 2 + 3 |

### Sequence of a request and later adjustment

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant Policy as nprobe policy
    participant FAISS
    participant Metrics
    Client->>API: POST /search(q, k=10)
    API->>Policy: Read current nprobe
    Policy-->>API: nprobe=16
    API->>FAISS: Search(q, k, nprobe=16)
    FAISS-->>API: IDs and distances
    API-->>Client: Search response
    API->>Metrics: Record latency, nprobe, status
    Note over Metrics,Policy: At a later control interval
    Metrics->>Policy: p95, count, QPS
    Policy->>Policy: Apply thresholds, bounds, cooldown
    Note over Policy: New setting affects future requests
```

### Concurrency decision

Avoid mutating one shared `index.nprobe` while other threads are searching unless the chosen FAISS API and synchronization make that safe. Preferred: **per-query search parameters** if supported by our FAISS Python version and index type. Otherwise, protect configuration/search operations appropriately or use a deliberately single-search-worker prototype, and document the throughput implications. Record the `nprobe` actually used, not just the most recent global value. Also limit FAISS/OpenMP thread counts to avoid hidden oversubscription.

**Acceptance check:** A request trace can be followed across API, FAISS, metrics, and controller. A concurrent test confirms that requests use valid `nprobe` values and return the expected number of results.

## 6. How Our Adaptive Controller Will Work

### First, calibrate a safe search range

On **validation queries**, sweep candidate `nprobe` values for each dataset/index configuration. Compute mean Recall@10 using exact top-10 ground truth. Choose the smallest tested `nprobe` meeting the proposed 90% threshold, and save the calibration table and configuration. The value is **dataset-specific**; do not reuse the SIFT floor for GloVe or Deep. If no tested setting meets the threshold, report the failure and revise the experiment design explicitly.

Example **illustrative, not measured**: `nprobe = [2,4,8,16,32]` yields recall `[0.68,0.79,0.91,0.96,0.98]`. The floor would be 8. This only constrains **average recall on the calibration distribution**, not every query's accuracy.

### Next, implement a small, explainable controller

Use a discrete candidate set such as `[8, 12, 16, 24, 32]` after calibration. At regular control intervals, examine a recent window of client-observed latencies. If there are too few samples, **hold** the setting. If p95 is above an upper threshold, step down. If p95 is below a lower threshold and capacity seems available, step up. Otherwise hold. Wait a cooldown interval after each change so the effect can be observed.

**Proposed example thresholds, to calibrate:** target 50 ms, lower 40 ms, upper 50 ms; minimum 100 samples/window; controller interval 2 s; cooldown 4 s. These are initial engineering examples, not final values. We may need longer windows because p95 is unstable with small samples.

```text
Every control interval:
    read a completed measurement window
    if sample count is too small: HOLD
    if cooldown has not elapsed: HOLD
    if p95 > upper_threshold:
        move down one allowed nprobe step
    else if p95 < lower_threshold:
        move up one allowed nprobe step
    else:
        HOLD
    clamp to [minimum recall-safe nprobe, configured maximum]
    log old value, new value, p95, samples, reason
```

### What prevents oscillation?

Without safeguards, the controller may alternate between two settings every few seconds. **Hysteresis** creates a deadband; **cooldown** allows measurements to settle; **one-step changes** limit abrupt shifts; **minimum sample count** avoids overreacting to sparse traffic; **smoothing** can reduce noise but must not hide real spikes. We should graph `nprobe` over time to inspect stability.

### Critical implementation detail: measurement contamination

A rolling window can contain requests executed at several `nprobe` values, and requests may finish after the controller changes its setting. Always log the parameter per request and the decision time. For clear experiments, consider non-overlapping windows, cooldowns, and a minimum number of samples after a change. Otherwise, the controller might react to latency caused by the *previous* configuration.

### Controller state machine

```mermaid
flowchart TD
    A[Read recent window] --> B{Enough samples?}
    B -- No --> H[Hold]
    B -- Yes --> C{Cooldown finished?}
    C -- No --> H
    C -- Yes --> D{p95 above upper bound?}
    D -- Yes --> E[Step down if above recall-safe floor]
    D -- No --> F{p95 below lower bound?}
    F -- Yes --> G[Step up if below maximum]
    F -- No --> H
    E --> L[Log decision and reason]
    G --> L
    H --> L
```

### What the controller does not know

It knows latency, load-related metrics, and the **offline** recall calibration. It does not know the exact true neighbors of an arbitrary online query. Do not label a dashboard's current recall as a directly observed live metric unless the system explicitly evaluates sampled queries against ground truth. We will evaluate accuracy separately on held-out query sets.

**Acceptance check:** Unit tests verify high/low/deadband latency, cooldown, insufficient samples, bounds, and an overload case at the recall floor. An experiment trace shows decisions with human-readable reasons.

## 7. How a Search Request Will Be Processed

### API surface

- `POST /search`: accept one query vector and `k` (initially restrict to `k=10` for controlled experiments); return IDs, distances, applied `nprobe`, and server search timing.
- `GET /health`: indicate readiness and index availability.
- `GET /metrics`: expose aggregate counters/latency summaries for experiments; avoid changing controller state on read.
- `GET /config`: show dataset, dimension, metric, `nlist`, controller mode, and safe bounds (read-only for MVP).

### Example request and response

```http
POST /search
Content-Type: application/json

{"vector": [0.12, 0.35, 0.78], "k": 10}
```

The example vector is intentionally shortened; a real SIFT query must contain **128** components. A successful response may look like:

```json
{
  "ids": [7, 12, 25, 31, 42, 48, 53, 61, 73, 84],
  "distances": [0.10, 0.12, 0.15, 0.17, 0.19, 0.20, 0.22, 0.24, 0.25, 0.28],
  "nprobe": 16,
  "search_ms": 3.8
}
```

The values are illustrative. Distances depend on the metric; they are not universal similarity scores.

### Error handling

Reject a vector of the wrong dimension, non-finite values, missing fields, unsupported `k`, and requests before the index is ready. Use consistent JSON error responses and log the status code. An HTTP 200 does not imply the retrieved neighbors are exact; it means the search completed successfully.

### Three latency measurements

**FAISS time** measures only the call to search. **Application time** measures API-side processing. **Client-observed end-to-end time** includes network, queuing, serialization, and response transfer. The proposed SLO uses the **client-observed** measurement; the controller may need a service-side proxy if it cannot see client latency directly. We must state which signal controls adaptation and why, and not equate FAISS time with end-to-end time.

**Acceptance check:** Valid and invalid requests behave predictably; responses contain actual applied `nprobe`; the load generator can match request IDs and timestamps to response records.

## 8. Tools and Technologies We Will Use

**Minimal stack:** Python 3.11 or another pinned supported version; `faiss-cpu`; `numpy`; `fastapi`; `uvicorn`; `httpx` for a lightweight asynchronous load client; `pandas`; `matplotlib`; `pytest`; `psutil`. Docker is recommended for reproducibility but not essential to the first milestone. Prometheus/Grafana are optional; CSV or Parquet traces are sufficient for scientific evaluation.

### First setup on a CPU machine

```bash
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install faiss-cpu numpy fastapi uvicorn httpx pandas matplotlib pytest psutil pyyaml
python -c "import faiss; print(faiss.__version__)"
```

Pin versions in `requirements.txt` or a lockfile after a known-working environment is established. FAISS installation support varies by OS and Python version; if native Windows installation is difficult, use WSL2 or a Linux container rather than spending the project on package troubleshooting.

### Why not use paid cloud infrastructure?

The research variable is ANN search effort, not server provisioning. A single controlled CPU machine reduces cost and experimental confounding. If hardware changes between runs, the comparison becomes difficult to interpret. Record CPU model, RAM, OS, FAISS version, thread settings, and thermal/power conditions where possible.

**Acceptance check:** All three teammates can create an environment, import FAISS, and run a short index-build smoke test from the README.

## 9. Our Three Datasets and How We Will Prepare Them

**Confirmed by professor: exactly three dataset families for this project.**

| Family | Typical content | Dimension | Required preparation |
|---|---|---:|---|
| SIFT1M | Local image descriptors | 128 | Load benchmark binary format; use dataset-compatible L2 metric |
| GloVe-100 | Word embeddings | 100 | Verify selected benchmark variant and query/ground-truth protocol; choose metric deliberately |
| Deep1M | Learned image descriptors | **Verify selected artifact** | Verify actual dimension, format, source, and recommended metric |

Do not hardcode Deep1M as 96D without checking the specific file. “GloVe-100” describes a family/representation, but a raw word-vector text file is not automatically a benchmark with independent query vectors and exact ground truth. Document precisely which artifact is used and how queries are selected.

### Repeatable preparation protocol

1. **Acquire** from a documented source; record URL, file names, version, and checksums when possible.
2. **Inspect** count, dtype, dimensionality, finite values, and distribution; do not silently truncate or normalize.
3. **Split** into database vectors, IVF training samples, calibration queries, and **held-out** test queries; avoid overlapping evaluation queries.
4. **Choose metric** for each dataset and apply exactly the same preprocessing to exact and approximate indexes.
5. **Build exact ground truth** for calibration/test queries, using a supplied verified reference or exact FAISS flat search. Large exact computations may require batching.
6. **Train IVF** on representative training vectors, then add the database vectors.
7. **Calibrate** recall versus `nprobe` on calibration queries only.
8. **Evaluate** final methods on held-out test queries, with the same query order/distribution per comparison.

### Resource management

Start with perhaps 10k–100k vectors to debug, then use the largest reproducible subset that fits the hardware and schedule. A one-million-vector float32 matrix at 128 dimensions occupies about 512 MB **before** index overhead, exact-reference storage, duplicate arrays, and operating-system overhead. Memory planning must include all of these. If full Deep1M is infeasible, state the subset used.

### Dataset manifest

Store one manifest per dataset with `name`, `source`, `dimension`, `metric`, `normalization`, `database_count`, `training_count`, `calibration_query_count`, `test_query_count`, `seed`, `index_nlist`, and exact-ground-truth method. This makes experimental results auditable.

**Acceptance check:** Each dataset has a documented manifest, an IVF index, and exact test ground truth. The calibration and test query sets are distinct. All methods use the same database and held-out queries.

---

# Part III — How We Will Prove It Works

## 10. What Will We Compare Our System Against?

A comparison is only meaningful if the baselines are not deliberately weak.

| Method | Parameter behavior | Why include it? |
|---|---|---|
| Fixed-low | Constant small `nprobe` | Shows low-cost/low-recall operating point |
| Fixed-high | Constant large `nprobe` | Shows quality-oriented operating point |
| **Tuned fixed** | One `nprobe` chosen on validation workloads | **Strong baseline** against which adaptation must justify complexity |
| Adaptive | `nprobe` selected by controller | Our proposed method |

The fixed-low value must not be chosen so low that it violates the accuracy constraint while adaptive is held to 90% without clearly flagging that difference. We should present both the **full unconstrained trade-off** and the **accuracy-constrained comparison**. A fixed-high setting that breaches latency under overload is still useful, but its limitations must be reported fairly.

### How to tune the strong baseline

Use validation queries and pilot load scenarios—not final test runs—to select a fixed `nprobe` that meets the quality floor and has a favorable latency profile across representative loads. Freeze that setting before test evaluation. Do not retune the fixed baseline using test results while leaving adaptive unchanged, or vice versa.

### Fairness checklist

Same index family and `nlist`, vector subset, metric, queries, machine, thread count, offered load, warm-up, measurement duration, request timeout, and logging overhead. Randomize or alternate run order to reduce thermal and background-load bias. Use repeated runs and show variation. Additional HNSW or IVF-PQ comparisons are optional, not necessary for the core research question.

**Acceptance check:** A single experiment configuration can switch methods without changing dataset or workload definitions. The report explains how each baseline was chosen.

## 11. How Will We Test the System?

### First: verify a feasible trade-off exists

Before building the controller, sweep `nprobe` and chart recall against isolated search latency. If recall does not change materially across useful settings, or the service overhead dominates FAISS time, adaptive probing may have little benefit. This is a **feasibility gate**, not a failure of the project.

### Core workload scenarios

| Scenario | Offered load | What we want to learn |
|---|---|---|
| Light steady | Low constant rate | Can adaptive use spare budget to improve recall? |
| Moderate steady | Medium constant rate | Does controller stabilize? |
| Heavy steady | High constant rate | Does reducing probe work improve p95 or SLO compliance? |
| Spike | Low → high abruptly | How fast does it react; how many misses occur? |
| Recovery | High → low | Does it restore search quality without oscillation? |
| Optional distribution shift | Same rate, different query mix | Does offline recall calibration remain representative? |

### Offered load versus completed throughput

A client trying to send 200 QPS is not evidence the server completed 200 QPS. Report **offered request rate**, **completed QPS**, **timeouts/errors**, and latency. Prefer an **open-loop** generator that schedules arrivals at a target rate for load experiments; a closed-loop client that waits for each response can unintentionally reduce offered load when the server slows down (coordinated omission). If using a closed-loop client, clearly disclose its limitations.

### Experimental procedure

1. Start the service with a specified dataset, index, controller mode, and random seed.
2. Warm the index/service with a documented pre-run workload.
3. Run the same pre-generated query sequence and offered arrival schedule for each method.
4. Log each request: scenario, method, dataset, timestamp, latency, status, `nprobe`, and query identifier.
5. Log each controller decision separately: window, p95, sample count, old/new setting, reason.
6. Repeat runs (proposed: at least three; more if variance is large).
7. Summarize distributions and confidence/variation rather than only one best run.

### Avoid false conclusions

Do not compare only successful responses if one method timed out frequently. Do not use the same query set for parameter tuning and final claims. Do not change `nlist` between adaptive and fixed runs unless it is an explicitly separate experiment. Do not infer recall from latency. If server overload makes every configuration miss 50 ms, say so.

**Acceptance check:** Another teammate can rerun a scenario from a configuration file and obtain a new raw trace with the same columns, workload shape, and software/hardware metadata.

## 12. How Will We Measure Success?

### Recall@10: did we retrieve the right neighbors?

For query `q`, let `E_10(q)` be the exact top-10 IDs and `A_10(q)` the approximate top-10 IDs.

$$
\operatorname{Recall@10}(q)=\frac{|E_{10}(q)\cap A_{10}(q)|}{10}
$$

If eight IDs occur in both sets, recall is `8/10 = 0.80`. Average this value across held-out test queries. The 90% proposed constraint refers to this **average** unless the team defines a stricter per-query requirement. Handle duplicate IDs and invalid result IDs carefully.

### p95 latency: how slow is the tail?

Collect client-observed elapsed time for every request in a measurement window. Sort latencies; p95 is the value at or around the 95th percentile according to a **declared percentile convention**. For example, with 100 measured requests, the nearest-rank p95 is the 95th sorted observation. We target `p95 ≤ 50 ms` in the specified window and offered-load region. Include errors/timeouts separately and state their treatment.

### Throughput and deadlines

$$
\mathrm{QPS}=\frac{\text{successfully completed requests}}{\text{measurement seconds}}
$$

$$
\mathrm{DeadlineMissRate}=\frac{\#\{\text{requests with latency}>50\mathrm{ms}\}}{\text{eligible requests}}
$$

If 900 of 1,000 requests finish successfully and 90 of those take more than 50 ms, report the 90 slow successes **and** 100 failures/timeouts. Do not hide the latter by using successful-request latency alone. We should also report p50, errors, CPU usage, memory, and adjustment count.

### Accuracy versus latency: a two-objective result

A controller that reduces latency by dropping recall from 95% to 60% is not a success under our proposed accuracy constraint. A controller that preserves 90% recall but cannot meet p95 during severe overload may still teach us the feasible operating region. Report both outcomes on the same plot or table.

### Controller overhead

Compare adaptive service cost with monitoring/control enabled against comparable fixed-mode service cost. Log controller CPU time, decision frequency, and instrumentation overhead where feasible. The controller should not consume so much capacity that it negates any search savings.

**Acceptance check:** Each final run produces recall, p50/p95, offered/achieved QPS, error/timeout counts, deadline misses, and `nprobe` trace. Formulas and denominator choices are documented.

## 13. How Will We Analyze and Present Our Results?

### Required plots and their questions

1. **Recall@10 vs `nprobe`** — What is the minimum recall-safe probe count for each dataset?
2. **Search latency vs `nprobe`** — Is probing effort measurably expensive on our machine?
3. **Recall vs p95 latency** — Which methods lie on a useful trade-off frontier?
4. **p95 latency vs offered QPS** — At what load does each method miss the target?
5. **Time series of offered QPS, p95, and `nprobe`** — Does the controller respond to spikes and recover?
6. **Deadline misses and errors by method** — Are tail-latency improvements meaningful or artifacts of dropped requests?
7. **Controller decisions over time** — Is it stable or oscillating?

### Interpret results rather than decorating slides

If adaptive beats fixed-high under spikes but not tuned-fixed, explain that the improvement comes from avoiding an unnecessarily expensive setting, not necessarily from a better policy than good static tuning. If it beats tuned-fixed only during rapidly changing load, identify the conditions. If recall falls on held-out queries despite validation calibration, discuss distribution shift and the limits of average recall guarantees. If p95 does not improve, investigate API overhead, CPU saturation, too-small probe differences, or delayed feedback.

### Proposed result table (leave blank until measured)

| Dataset | Scenario | Method | Mean Recall@10 | p95 ms | Offered QPS | Completed QPS | Miss % | Error % |
|---|---|---|---:|---:|---:|---:|---:|---:|
| SIFT1M | Spike | Fixed tuned | TBD | TBD | TBD | TBD | TBD | TBD |
| SIFT1M | Spike | Adaptive | TBD | TBD | TBD | TBD | TBD | TBD |

**Acceptance check:** Every plotted claim can be traced to raw experiment files, a configuration, and a repeatable analysis script. We report counterexamples and limitations.

---

# Part IV — How We Will Implement It as a Team

## 14. GitHub Repository and Implementation Structure

```text
slo-aware-vector-search/
├── README.md
├── requirements.txt
├── pyproject.toml                 # optional, choose one dependency authority
├── Dockerfile                     # recommended
├── configs/
│   ├── sift.yaml
│   ├── glove.yaml
│   ├── deep.yaml
│   └── workloads/
├── app/
│   ├── main.py                    # FastAPI routes and lifecycle
│   ├── search.py                  # FAISS wrapper and per-request parameters
│   ├── policy.py                  # fixed/adaptive nprobe state
│   ├── controller.py              # feedback decisions
│   └── metrics.py                 # request/window observations
├── data/                          # ignored large files
├── indexes/                       # ignored generated indexes
├── scripts/
│   ├── prepare_dataset.py
│   ├── build_index.py
│   ├── make_ground_truth.py
│   └── calibrate.py
├── experiments/
│   ├── load_client.py
│   ├── run_scenario.py
│   └── analyze.py
├── tests/
│   ├── test_search.py
│   ├── test_controller.py
│   ├── test_api.py
│   └── test_metrics.py
├── results/
│   ├── raw/
│   └── figures/
└── docs/
    ├── decisions.md
    ├── datasets.md
    └── methodology.md
```

### Agree on interfaces before parallel coding

`search(query: np.ndarray, k: int, nprobe: int) -> (ids, distances, search_ms)`; `controller.observe(window_stats) -> decision`; `metrics.record(request_record)`; `run_scenario(config) -> trace_path`. Define array shape `(1,d)` versus `(d,)`, distance ordering, error behavior, and thread safety. These are **proposed contracts**; adjust once together, then keep them stable.

### Version-control practice

Create feature branches, require at least one teammate review for major changes, run tests before merging, and record architectural decisions in `docs/decisions.md`. Add dataset archives, large index files, secrets, and raw bulk outputs to `.gitignore`; keep small example configs and reproducible scripts in Git. Tag the commit used for final reported experiments.

**Acceptance check:** A fresh clone can run tests and rebuild an index from documented input files without requiring untracked private code.

## 15. How We Will Divide the Work

| Workstream | Primary responsibility | Concrete outputs | Depends on |
|---|---|---|---|
| **Member 1: Data + index** | Dataset formats, exact reference, IVF build, recall sweep | Loader, manifests, indexes, calibration CSV | Dataset selection and hardware |
| **Member 2: API + workload** | FastAPI, metrics, load generator, client latency | Endpoints, traces, workload scenarios | Search interface |
| **Member 3: Controller + experiments** | Feedback policy, safe bounds, comparative runner, analysis | Controller tests, decision traces, plots | Calibration and metrics interfaces |

### Integration points we must not postpone

At the end of Week 2, Member 1 supplies a callable search interface. Member 2 can build the API against a fake search backend before then. Member 3 can unit-test the controller with synthetic windows before real latency data exists. By Week 3, integrate **one dataset end-to-end** before adding more datasets. Every teammate should help review experimental design and the final report; no one should be the only person who understands their module.

### Weekly team sync (20–30 minutes)

Each member demonstrates a working artifact, not just describes progress. Confirm next interface dependency, identify blockers, and assign one small integration test. Record decisions and action items in the repository.

**Acceptance check:** Each workstream has an owner, a demonstrable deliverable, and at least one teammate who can run or review it.

## 16. Our Seven-Week Implementation Plan

| Week | Goal | Concrete deliverables | Gate to continue |
|---|---|---|---|
| **1** | Establish feasibility | Repo, environment, first SIFT subset, exact flat baseline, initial IVF index | FAISS search works; vectors and dimensions validated |
| **2** | Quantify trade-off | `nprobe` sweep, recall/latency plot, dataset manifests, safe-floor method | Measurable trade-off or documented reason to adjust scope |
| **3** | Serve queries | FastAPI `/search`, `/health`, metrics, load generator, fixed modes | End-to-end query and latency trace work |
| **4** | Close feedback loop | Controller, cooldown/hysteresis, bounds, unit and concurrency tests | `nprobe` changes safely under scripted load |
| **5** | Run comparisons | Three datasets, fixed-low/high/tuned/adaptive, steady and spike runs | Complete raw traces with repeatable configs |
| **6** | Analyze and refine | Plots, repeats, overhead, limitations, draft ACM report | Claims supported by evidence and counterexamples |
| **7** | Package and present | Final report, slides, README, demo, reproducibility check | Teammate can rerun key experiment from fresh setup |

### Must-have / should-have / stretch

**Must:** three datasets, IVF-Flat, exact reference, fixed baselines, controller, load scenarios, recall/p95 measurements, report. **Should:** Docker, automated runner, resource metrics, decision trace. **Stretch:** HNSW, IVF-PQ, Grafana, advanced control policies. Do not begin stretch features until all must-have experiments run end-to-end.

### First two meetings

**Meeting 1:** agree repository, machine, data sources, metric per dataset, branch rules, and component contracts. **Meeting 2:** review SIFT recall/latency sweep and decide whether 50 ms and 90% are feasible on the chosen hardware; freeze the first controller candidate set.

**Acceptance check:** Each week ends with a demonstrable artifact and a decision on whether the next milestone is feasible.

---

# Part V — Risks and Completion

## 17. What Could Go Wrong and How Will We Handle It?

| Risk | Why it matters | Practical mitigation |
|---|---|---|
| `nprobe` barely changes end-to-end latency | Adaptation cannot fix dominant API/queue overhead | Measure FAISS and end-to-end time separately; run feasibility sweep first |
| Calibration recall does not generalize | Online queries may be harder than validation queries | Held-out tests, optional distribution-shift scenario, clear average-recall language |
| Controller oscillates | Unstable latency and quality | Hysteresis, cooldown, bounded steps, decision traces |
| Too few samples for p95 | Percentile is noisy | Minimum sample count and longer windows; report uncertainty |
| Concurrent parameter mutation | Requests may use wrong probe setting | Per-query FAISS params or synchronized access; concurrency tests |
| Severe overload | SLO impossible even at safe minimum | Hold accuracy floor, record misses, identify feasible load region |
| Unfair fixed baseline | Exaggerates adaptation benefit | Include validation-tuned fixed setting; freeze before test |
| Dataset incompatibility | Wrong dimension/metric invalidates results | Dataset manifest and metric/shape tests |
| Ground-truth errors | Recall numbers become meaningless | Exact reference checks, duplicate-ID handling, spot verification |
| Workload generator bottleneck | Offered QPS is misleading | Measure client scheduling, achieved QPS, errors, timeouts |
| Hardware variation | Run-to-run bias | Same machine, controlled threads, repeated runs, randomized order |
| Scope creep | Missed report deadline | Freeze MVP; prioritize core plots over dashboards |

### Negative results are legitimate

The course project instructions emphasize a meaningful systems/algorithmic investigation, at least two meaningful baselines, quantitative evaluation, and explanation of trade-offs. They explicitly allow unexpected or negative results when analyzed properly. We should not tune the report to force a victory for adaptation.

**Acceptance check:** Each major risk has a test, a mitigation, or a clearly documented limitation in the final report.

## 18. How Will We Know the Project Is Complete?

### Functional validation

- [ ] Dataset loaders reject inconsistent dimensions and invalid values.
- [ ] IVF training, adding, saving, reloading, and search work for all three families.
- [ ] Exact ground truth and Recall@10 computations are validated on a tiny hand-checkable example.
- [ ] API returns valid IDs, distances, and the applied `nprobe`; malformed requests fail clearly.
- [ ] Controller respects the recall-safe floor, maximum, cooldown, and sample requirements.
- [ ] Concurrent requests do not corrupt index configuration or measurements.

### Research validation

- [ ] Fixed-low, fixed-high, and tuned-fixed baselines are compared with adaptive mode.
- [ ] Calibration and held-out test queries are separated.
- [ ] Light, moderate, heavy, spike, and recovery workloads are evaluated or justified if excluded.
- [ ] Each comparison uses the same dataset, metric, index, hardware, and offered load.
- [ ] Recall, p50/p95, offered/achieved QPS, errors, deadline misses, and controller behavior are reported.
- [ ] Runs are repeated, with variation and limitations discussed.
- [ ] All reported charts derive from saved raw data and reproducible scripts.

### Submission validation

- [ ] ACM-format final report is complete (course document specifies a six-page final report).
- [ ] Final presentation explains the problem, controller, baselines, methodology, and evidence.
- [ ] README documents environment, dataset acquisition, build, API, and experiment commands.
- [ ] Results can be reproduced from a tagged Git commit and configuration files.
- [ ] No claimed measurements are invented, and unresolved issues are disclosed.

**Definition of done:** A teammate who did not write the controller can clone the repository, run the documented experiment, inspect the controller's decisions, reproduce the key graphs, and explain whether adaptation improves the trade-off under the tested conditions.

---

# Appendix A — Mathematical Reference for Our Experiments

This appendix contains only mathematics we need to implement or interpret the project.

**Euclidean distance:**

$$
d_2(x,q)=\sqrt{\sum_{j=1}^{d}(x_j-q_j)^2}
$$

**Cosine similarity:**

$$
\operatorname{cos}(x,q)=\frac{x\cdot q}{\lVert x\rVert_2\lVert q\rVert_2}
$$

For normalized vectors, ranking by inner product is equivalent to ranking by cosine similarity. Normalization is a dataset-specific decision.

**K-means coarse quantizer:**

$$
\min_{c_1,\ldots,c_{nlist}}\sum_{i=1}^{N}\min_{j\in\{1,\ldots,nlist\}}\lVert x_i-c_j\rVert_2^2
$$

IVF uses learned centroids to assign vectors to inverted lists. `nprobe` determines how many of those lists are scanned per query.

**Mean Recall@k over Q held-out queries:**

$$
\overline{R@k}=\frac{1}{Q}\sum_{i=1}^{Q}\frac{|E_k(q_i)\cap A_k(q_i)|}{k}
$$

**Client-observed request latency:**

$$
L_i=t_{\mathrm{response},i}-t_{\mathrm{send},i}
$$

**Throughput:**

$$
\mathrm{QPS}=\frac{N_{\mathrm{successful}}}{T_{\mathrm{seconds}}}
$$

**Deadline-miss proportion:**

$$
M=\frac{N_{\mathrm{successful\ requests\ with}\ L_i>50\mathrm{ms}}}{N_{\mathrm{eligible\ requests}}}
$$

Report failures/timeouts separately, and specify the denominator and treatment of failures in SLO accounting. A p95 ≤ 50 ms objective approximately corresponds to at most 5% slow requests under a consistent percentile definition, but finite samples and errors require care.

**Numerical recall example:** exact IDs `{1,2,3,4,5,6,7,8,9,10}`; IVF IDs `{1,2,3,4,5,6,7,8,11,12}`. Intersection has eight IDs, so Recall@10 = `8/10 = 0.8`.

---

# Appendix B — Practical Code Examples

These examples illustrate a minimal implementation path. Check FAISS API behavior and installed version before relying on concurrent searches. The full project should separate files and add logging, configuration, and error handling.

## B1. Build IVF and exact reference on a small synthetic dataset

```python
import numpy as np
import faiss

rng = np.random.default_rng(42)
d, n, nlist = 32, 20_000, 64
xb = rng.normal(size=(n, d)).astype("float32")
queries = rng.normal(size=(200, d)).astype("float32")

# Keep the metric identical for exact and approximate search.
exact = faiss.IndexFlatL2(d)
exact.add(xb)
_, gt_ids = exact.search(queries, 10)

quantizer = faiss.IndexFlatL2(d)
ivf = faiss.IndexIVFFlat(quantizer, d, nlist, faiss.METRIC_L2)
ivf.train(xb[:10_000])
ivf.add(xb)

for nprobe in [1, 2, 4, 8, 16, 32, 64]:
    ivf.nprobe = nprobe  # Sequential offline calibration only.
    _, ids = ivf.search(queries, 10)
    recall = np.mean([
        len(set(a).intersection(set(e))) / 10
        for a, e in zip(ids, gt_ids)
    ])
    print(f"nprobe={nprobe:2d}, Recall@10={recall:.3f}")

faiss.write_index(ivf, "example_ivf.index")
```

**Why this matters:** it proves the indexing and recall measurement path before any API or controller exists. For real datasets, use proper training/calibration/test splits, validated metrics, and separate latency measurements.

## B2. Measure FAISS search latency during calibration

```python
from time import perf_counter_ns
import numpy as np

# Run warm-up queries before measuring.
for _ in range(10):
    ivf.search(queries[:1], 10)

latencies_ms = []
for q in queries:
    start = perf_counter_ns()
    ivf.search(q.reshape(1, -1), 10)
    latencies_ms.append((perf_counter_ns() - start) / 1e6)

print("p50 ms:", np.percentile(latencies_ms, 50))
print("p95 ms:", np.percentile(latencies_ms, 95))
```

This measures isolated local search time, **not** client-observed SLO latency. Repeat per `nprobe` value and report sample counts and hardware.

## B3. Simple bounded controller, suitable for unit tests

```python
from dataclasses import dataclass

@dataclass
class Decision:
    nprobe: int
    reason: str

class ProbeController:
    def __init__(self, candidates, initial, low_ms=40.0,
                 high_ms=50.0, min_samples=100, cooldown_s=4.0):
        self.candidates = sorted(set(candidates))  # already recall-safe
        assert initial in self.candidates
        self.current = initial
        self.low_ms = low_ms
        self.high_ms = high_ms
        self.min_samples = min_samples
        self.cooldown_s = cooldown_s
        self.last_change = float("-inf")

    def decide(self, *, p95_ms, samples, now_s):
        if samples < self.min_samples:
            return Decision(self.current, "insufficient_samples")
        if now_s - self.last_change < self.cooldown_s:
            return Decision(self.current, "cooldown")
        i = self.candidates.index(self.current)
        if p95_ms > self.high_ms and i > 0:
            new_i, reason = i - 1, "latency_high"
        elif p95_ms < self.low_ms and i < len(self.candidates) - 1:
            new_i, reason = i + 1, "headroom"
        else:
            return Decision(self.current, "hold_or_at_bound")
        self.current = self.candidates[new_i]
        self.last_change = now_s
        return Decision(self.current, reason)
```

The caller must ensure candidate values are recall-safe for the current dataset, and only feed the controller valid completed windows. Add metrics smoothing, window isolation, and safe integration with concurrent FAISS searches before performance experiments.

## B4. FastAPI request skeleton

```python
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import numpy as np

app = FastAPI()

class SearchRequest(BaseModel):
    vector: list[float]
    k: int = 10

# Initialize the actual index and policy during app startup.
index = None
policy = None
expected_dim = None

@app.get("/health")
def health():
    return {"ready": index is not None}

@app.post("/search")
def search(request: SearchRequest):
    if index is None or policy is None:
        raise HTTPException(status_code=503, detail="Index not ready")
    if request.k != 10 or len(request.vector) != expected_dim:
        raise HTTPException(status_code=422, detail="Invalid k or dimension")
    q = np.asarray(request.vector, dtype="float32")
    if not np.all(np.isfinite(q)):
        raise HTTPException(status_code=422, detail="Non-finite vector")
    # Implement search_with_parameters to apply nprobe safely PER REQUEST.
    nprobe = policy.current_snapshot()
    ids, distances, search_ms = search_with_parameters(q, 10, nprobe)
    return {"ids": ids, "distances": distances,
            "nprobe": nprobe, "search_ms": search_ms}
```

`search_with_parameters` and `current_snapshot` are **interfaces to implement**, not functions supplied by FAISS. The actual code must record status/latency and handle concurrent access. Do not present this skeleton as a fully runnable server.

## B5. Per-query FAISS search parameter pattern

Recent FAISS Python builds expose search-parameter support for certain IVF index types. Verify against the installed version and test with concurrency:

```python
# Illustrative API pattern; verify support for your faiss-cpu version.
params = faiss.SearchParametersIVF(nprobe=16)
distances, ids = ivf.search(query_batch, 10, params=params)
```

If this signature is unsupported, do not silently fall back to unsynchronized shared `ivf.nprobe` mutation. Choose a safe alternative and document it.

## B6. Lightweight load-client pattern

```python
import asyncio
import time
import httpx

async def send_one(client, url, vector, query_id):
    t0 = time.perf_counter()
    try:
        response = await client.post(url, json={"vector": vector, "k": 10})
        status = response.status_code
    except httpx.RequestError:
        status = "network_error"
    return {"query_id": query_id,
            "latency_ms": (time.perf_counter() - t0) * 1000,
            "status": status}

# For research-grade load generation, schedule arrivals independently of
# response completion; enforce concurrency limits and record scheduling lag.
```

The snippet demonstrates timing only. The final harness must implement reproducible open-loop arrival scheduling, deadlines, concurrency limits, query sampling, and trace persistence.

## B7. Minimal unit-test scenarios for the controller

```python
def test_never_below_safe_floor():
    c = ProbeController([8, 16, 32], initial=8, min_samples=2)
    assert c.decide(p95_ms=100, samples=10, now_s=10).nprobe == 8

def test_steps_down_when_slow():
    c = ProbeController([8, 16, 32], initial=32, min_samples=2)
    d = c.decide(p95_ms=70, samples=10, now_s=10)
    assert (d.nprobe, d.reason) == (16, "latency_high")

def test_ignores_sparse_window():
    c = ProbeController([8, 16, 32], initial=16, min_samples=100)
    assert c.decide(p95_ms=100, samples=5, now_s=10).nprobe == 16
```

---

# Appendix C — Configuration Examples

```yaml
project:
  name: slo-aware-vector-search
  seed: 42

dataset:
  name: sift1m
  dimension: 128
  metric: l2
  normalization: none
  # Replace paths with documented downloaded artifacts.
  base_path: data/sift/base.fvecs
  query_path: data/sift/query.fvecs

index:
  type: ivf_flat
  nlist: 256            # CALIBRATE, not a confirmed optimum
  k: 10

quality:
  recall_at_10_min: 0.90
  calibration_path: results/calibration/sift.csv

controller:
  mode: adaptive
  target_p95_ms: 50.0
  lower_threshold_ms: 40.0  # PROPOSED
  upper_threshold_ms: 50.0  # PROPOSED
  interval_s: 2.0           # PROPOSED
  cooldown_s: 4.0           # PROPOSED
  min_samples: 100          # PROPOSED
  candidate_nprobes: []     # POPULATE FROM RECALL CALIBRATION

workload:
  kind: spike
  warmup_s: 20
  phases:
    - {duration_s: 60, offered_qps: 10}
    - {duration_s: 60, offered_qps: 100}
    - {duration_s: 60, offered_qps: 10}
  repetitions: 3

output:
  raw_dir: results/raw
  figures_dir: results/figures
```

**Do not copy the SIFT dimension or metric into other datasets.** Maintain one dataset manifest/config per family and record actual calibration-derived candidates. The rates, durations, and `nlist` above are examples for initial testing, not performance claims or final experimental values.

---

# Appendix D — Course Materials and Further References

## Materials supplied with this project

- **Vector Database Course Project.pdf** — project expectations, meaningful baselines, quantitative evaluation, ACM report/presentation requirements, approved dataset families. The professor has separately confirmed **three** datasets for our project; follow that confirmation rather than the conflicting generic PDF count.
- **Week 1 — Information Retrieval, Embeddings, and Similarity.pdf** — background for vector representation, similarity, and exact retrieval.
- **Week 2 — VDB Architecture, ANNS.pdf** — vector indexing and approximate search context.
- **Week 3 — K-Means, IVF.pdf** and **Lecture-3-K-means,-IVF.txt** — directly relevant to centroid training, inverted lists, and `nprobe`.
- **Week 4 — PQ, IVF-PQ.pdf**, **Week 4 — Time Complexity of Building and Searching IVF-PQ.pdf**, and **Lecture-4-PQ,-IVF-PQ.txt** — context for possible compression extensions; IVF-PQ is not core MVP scope.
- **Week 5 — Skip List, HNSW.pdf** and **Lecture-5-Skip-list,-HNSW.txt** — background for optional graph-index comparison.
- **Product_Quantization_for_Nearest_Neighbor_Search.pdf** — related indexing literature, not a requirement to implement PQ.
- **Course Project Review.txt** — prior project briefing and brainstorming context; engineering details in this handbook are proposed plans unless independently measured.

## External technical references to consult during implementation

- FAISS project and documentation: https://github.com/facebookresearch/faiss and https://faiss.ai/
- FAISS wiki: https://github.com/facebookresearch/faiss/wiki (indexes, search parameters, metric choices, threading)
- FastAPI documentation: https://fastapi.tiangolo.com/
- ANN benchmark context: https://ann-benchmarks.com/
- SIFT/Deep benchmark dataset sources and formats: verify from the course-approved source list and record exact artifact URLs in `docs/datasets.md`.

**Research-paper starting points (verify bibliographic metadata when citing):** Johnson, Douze & Jégou, *Billion-scale similarity search with GPUs* (FAISS); Jégou, Douze & Schmid, *Product Quantization for Nearest Neighbor Search* (context, not MVP); relevant ANN benchmarking and service-level performance literature. The final ACM report should use verified full references, not these shorthand pointers.

---

# Appendix E — First Team Meeting Checklist

**Before meeting:** all three teammates read Sections 1, 4, 5, 6, 10, and 16.

- [ ] Everyone can describe the project in two minutes without mentioning unrelated caching or LLM features.
- [ ] Confirm roles for data/index, API/workload, and controller/analysis.
- [ ] Choose the shared hardware/OS and pin a FAISS/Python environment.
- [ ] Create repository, issue board, branch policy, and weekly integration time.
- [ ] Verify exact sources/formats for SIFT1M, GloVe-100, and Deep1M.
- [ ] Agree on each dataset's metric and normalization policy.
- [ ] Agree on `search(query,k,nprobe)` and request-log schemas.
- [ ] Assign Week 1 exact-reference and IVF feasibility experiment.
- [ ] Decide how to measure client-observed latency and offered load.
- [ ] Mark 50 ms/90% as provisional until calibration; record any change with justification.
- [ ] Schedule a Week 2 demo of recall vs latency before controller implementation expands.

## One-page explanation teammates can reuse

We are building an approximate vector-search service using FAISS IVF-Flat. IVF divides vectors into clusters; `nprobe` controls how many clusters a query searches. A fixed `nprobe` may waste compute at high load or miss accuracy opportunities at low load. Our controller watches recent latency and adjusts `nprobe`, but never below a minimum chosen from offline recall calibration. We will implement the service in Python/FastAPI, run controlled variable-load experiments on SIFT1M, GloVe-100, and Deep1M, and compare adaptive search against fixed-low, fixed-high, and validation-tuned fixed settings. We will report Recall@10, p95 latency, throughput, errors, and SLO violations. Our goal is to learn **when** adaptive search helps and when it does not—not to claim it always wins.

---

**Document control:** This handbook is the consolidated project plan, not an experimental results report. Update the configuration and decision log after pilot measurements, preserve held-out evaluation data, and keep all reported conclusions traceable to reproducible runs.
