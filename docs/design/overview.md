# Adaptive vector search

The COEN 6317 project studies two decisions in a replicated vector search
system. A search node chooses how much of the index to search, and a proxy
chooses which replica receives each request.

FAISS IVF-Flat groups vectors into lists. Each query searches the nearest
`nprobe` lists. Searching more lists generally improves recall and adds
work per query. Calibration measures this tradeoff and selects the probe
values that meet the 0.90 mean Recall@10 floor.

```mermaid
flowchart LR
    Offline[Offline preparation and calibration] -->|Index and allowed probes| Nodes[Search replicas]
    Offline -->|Held-out queries and ground truth| Runner[Experiment runner]
    Runner -->|Scheduled requests| Proxy[Routing proxy]
    Proxy -->|Forward to one replica| Nodes
    Nodes -.->|Replies, readiness, and health| Proxy
```

Each replica loads the full index, admits requests to a bounded FIFO queue,
and runs one FAISS query at a time. Fixed mode keeps its configured probe.
Adaptive mode changes by one calibrated step using recent latency or the
node's health score. A request takes the probe in effect at dispatch.
[Node API](search-node-api.md) · [Health and control](health-and-control.md)

The proxy polls the replica pool and reads health headers from search replies.
It selects a ready replica with a free upstream slot and forwards the request
once. The runner computes Recall@10 from held-out queries and measures delivery
and end-to-end latency. Request IDs connect runner, proxy, and node logs.
[Routing policies and proxy API](distributed-routing.md)

## Evaluation

Offline preparation and calibration cover SIFT1M, Deep1M, and GloVe-100.
The formal SIFT1M experiments ran on one host with the same index, query split,
and image throughout. Scale Out varied replica count. Probe Shift varied load
with adaptive search. Weak Node compared round robin and health-aware routing
on the same uneven CPU allocation.
[Dataset setup](../dataset-setup.md) · [SIFT1M plan](sift1m-experiment-plan.md)
· [SIFT1M results](../validation/sift1m-formal-results.md)
· [GloVe-100 plan](glove100-experiment-plan.md)
