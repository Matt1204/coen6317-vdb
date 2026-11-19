# Project Overview: Adaptive Vector Search

Implementation update: the professor-feedback revision expands the system to a
fixed pool of search nodes behind a status-aware proxy. The reusable core and
fixed/adaptive node, calibration pipeline and health metric are now implemented; see [the handoff](../handoff.md), [distributed integration](distributed-integration.md)
and [search-node API](search-node-api.md). The historical single-service explanation
below describes the local-control baseline, not the complete distributed scope.

We are a team of three building a vector-search service for the COEN 6317 course project. The service will adjust how much data it searches according to how busy it is. We will test whether this gives better results than using the same search setting for every request.

This document explains the project without requiring prior context. Offline preparation, the search node, and local latency/health control are implemented. The proxy and the distributed experiment runner still need a detailed design. Section 6 names the documents that match the code.

## 1. The problem

A vector is a list of numbers representing something, such as an image feature or a word. Given a query vector, our service returns the ten closest vectors in a stored dataset.

Searching the entire dataset can be expensive. We use an existing library, **FAISS**, and its **IVF-Flat index** to search less data. The index groups vectors into clusters. For each query, it selects some nearby clusters and searches the vectors inside them.

The setting `nprobe` determines how many clusters to search. A larger value usually finds more of the true nearest neighbors, but requires more computation. A smaller value reduces the work, but may miss useful results.

This becomes interesting when requests arrive at different rates. With few requests, the service may have time to search more clusters. When requests arrive faster than it can process them, they wait in a queue. Searching fewer clusters may help the service catch up.

Our question is: **can we adjust `nprobe` as traffic changes to return accurate results on time more often than a fixed setting?**

## 2. Our approach

We will run the same service in two modes:

- **Fixed nprobe mode:** use one `nprobe` value for every query.
- **Adaptive nprobe mode:** periodically check recent request times and adjust `nprobe` for subsequent queries.

In adaptive nprobe mode, the **search controller** decides whether to increase, decrease, or keep the current `nprobe`. When requests take too long, it lowers the value by one allowed step. When there is enough time to spare, it raises it. Otherwise, it keeps the value unchanged.

Before running the service, we test several `nprobe` values against **ground truth**: the reference neighbor IDs supplied with the datasets. This identifies settings that meet our chosen accuracy requirement. The search controller can only choose from those settings; it cannot keep lowering accuracy just to make requests faster.

We are not developing a new indexing algorithm. Our work is to build this search controller, connect it to a working service, and measure whether its decisions help. A useful result also includes finding conditions where a fixed setting works just as well or better.

## 3. The three parts of the project

```mermaid
flowchart LR
    Prepare[Prepare data and indexes]
    Service[Run the search service]
    Runner[Run experiments and analyze results]
    Prepare -->|Saved index and allowed nprobe values| Service
    Prepare -->|Queries and correct answers| Runner
    Runner -->|Send queries at chosen rates| Service
    Service -->|Return results and save request records| Runner
```

### Offline preparation and calibration

This part turns the downloaded datasets into files that the service and experiments can use. It loads the vectors, checks their format and distance calculation, and builds a IVF index using FAISS for each dataset. The saved index is reused across comparisons so that a change in results comes from the search setting rather than from rebuilding the index differently.

The three datasets—SIFT1M, GloVe-100, and Deep1M—include queries and corresponding ground truth. Preparation checks those answers against the shared search definition and saves a calibration/evaluation split. Queries used to choose settings stay separate from queries reserved for final evaluation.

Next, this part runs queries directly through the shared search core at several `nprobe` values. For each value, it measures Recall and how long the search takes. These measurements choose the candidate `nprobe` values that the search controller may use. Here, **calibration** means measuring behavior to choose useful settings.

Its main outputs are the indexes, information needed to load them correctly, query sets with their ground truth, and a table of accuracy and search time for each tested `nprobe`. Direct FAISS timing does not include HTTP processing or requests waiting in a service queue. The node records those separately. End-to-end experiment totals still belong to the runner.

The [offline preparation and calibration design](offline-preparation-and-calibration.md) defines the workflow, outputs, checks, and implementation contracts. All four stages have been run for the three datasets. The approved development floor is 0.90 mean calibration Recall@10. Measured candidates and timings are in the [handoff validation](../validation/search-node-handoff.md). See the [dataset inventory](../datasets.md) for the source files.

### Online search service

This part exposes vector search through an HTTP API web service. At startup, it loads one index prepared offline and a configuration file that selects **fixed nprobe mode or adaptive nprobe mode**. A client sends a request with query vector; the service returns search results, and the `nprobe` actually used.

The service can receive multiple requests while a search is running, but **only one query executes in FAISS at a time**. Other requests wait in a queue and are processed in arrival order. For example, if query A is running when B and C arrive, B starts after A finishes, and C starts after B. If the queue is full, the service rejects the new request immediately.

This does not mean the whole service has only one thread. HTTP handling and the search controller remain able to run while the search worker is busy. FAISS may also use internal computation threads; their configuration stays fixed during comparisons. We keep query execution simple so that we can understand how search time leads to queueing as traffic increases.

In adaptive nprobe mode, the search controller periodically examines recent completed requests and decides whether to change `nprobe`. Latency mode uses queue-plus-search time. Health mode uses the versioned pressure score. Both move one measured candidate at a time. Each query reads the current setting when it is dispatched for search, and keeps that setting until it finishes. In fixed nprobe mode, the setting never changes.

The web service saves request timings, failures, queue information, and search controller decisions. These records explain what happened inside the server. The service does not calculate recall or decide whether the entire experiment succeeded; those jobs belong to the runner and analysis code.

The implemented HTTP contract is the [search-node API](search-node-api.md). Local latency and health control are defined in [health and control](health-and-control.md). The [online service design](online-search-service.md) specifies the latency-baseline queue, worker, and request records.

### Experiment runner and analysis

The runner acts as the client and runs the comparisons. It reads test queries, sends them to the HTTP service at chosen rates, and saves the responses. For example, an experiment might start with light traffic, suddenly increase the request rate, and then reduce it again. This lets us observe both how the service handles a traffic increase and how it recovers.

For each request, the runner records when it was sent, when a response arrived, whether it failed or timed out, and which neighbors vector(s) were returned. It compares those neighbors with the provided ground truth to calculate recall. It also measures the client end-to-end waiting time, which includes more than the server's query queue and search time.

The analysis combines client records with service records using request IDs. It can then show whether a delay came from queueing or searching, when the search controller changed `nprobe`, and how that change affected accuracy and completion times. Rejected and timed-out requests remain part of the results.

The runner also manages which configurations to compare and how to repeat them. Fixed nprobe mode and adaptive nprobe mode must be tested with the same index, query sequence, request schedule, and resources. Its outputs are saved experiment settings, raw records, summary tables, and plots that another teammate can reproduce.

The distributed runner design is still pending. Measured fixed, latency, and health node configurations already exist for each dataset. The runner still has to choose traffic patterns and how experiments start, stop, and repeat.

Offline preparation and the online service share the code for loading indexes, preparing query vectors, and calling FAISS. This keeps the search behavior consistent between local measurements and HTTP experiments.

## 4. How we will test the idea

We need to measure both speed and accuracy. A service that is fast because it returns poor results is not an improvement. A service that rejects many requests should not look good merely because its remaining responses are fast.

We have agreed to use:

- **On-time success rate:** the percentage of requests that return successfully within a chosen time limit. Our target is at least 95%. Late responses, rejections, errors, and timeouts do not count as on-time successes.
- **Recall@10:** how many of the ten correct neighbors appear in the response. Returning eight of them gives a recall of 80%. We will report averages for successful responses and, separately, for responses that arrive on time.

The development recall floor is 0.90 mean calibration Recall@10. The client response-time limit is not frozen. Node budgets and controller thresholds in the generated YAML files are development starting values.

We will compare adaptive nprobe mode with several fixed settings, including one chosen carefully from preliminary tests. The comparisons must use the same index, queries, request rates, and computing resources. We also need to inspect what happens during traffic increases and recovery, rather than report only one average for an entire run.

## 5. Where it will run and what we will build first

We plan to run formal experiments on one designated local computer, provisionally the project owner's machine. Everyone can develop on their own computer, but we will not mix timing results from different machines in the same comparison. The service can run on localhost; cloud deployment is not needed.

The original build order is below. Search, the fixed and adaptive node, and local development traffic checks are implemented for all three datasets. The distributed runner, proxy, and final comparisons are not.

1. **Make search work on one dataset.** Load the data, build an index, and check how accuracy and search time change with `nprobe`.
2. **Connect the service in fixed nprobe mode and a basic runner.** Send HTTP queries, save request records, and find the request rates at which queueing becomes noticeable.
3. **Add the search controller.** Change the traffic rate and inspect whether its adjustments reduce delays and restore accuracy when traffic falls.
4. **Run the full comparisons.** Extend to the planned datasets, repeat experiments, analyze the results, and prepare the course report and presentation.

Some settings can only be chosen in step 2 or 3. Timing a search directly does not tell us how long requests will wait in the running service.

## 6. What remains to be designed

The experiment runner still needs a detailed design. Its description here establishes responsibilities, not complete implementation instructions.

Coding agents should use the [search-node API](search-node-api.md), [health and control](health-and-control.md), and [offline preparation document](offline-preparation-and-calibration.md) for the implemented requirements. The [online service document](online-search-service.md) specifies the latency-baseline queue and worker. The earlier discussion draft is not present in this checkout. The [original Handbook](../Project%20Handbook.md) explains the initial proposal, but its detailed settings and schedule are not requirements for this implementation.

This project does not include a chatbot, embedding training, or cloud autoscaling.
Distributed request routing is part of the revised scope. The remaining work is
to connect the node to the proxy, calibrate status/control, and run the experiments.
