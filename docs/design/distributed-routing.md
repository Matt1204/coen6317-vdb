# Distributed Routing: How the Search System Becomes Distributed

Status: design agreed, not implemented. The implementation specification is
[distributed routing implementation](distributed-routing-implementation.md).

This document explains the distributed-routing feature to a reader who knows nothing
about it yet. It builds the mental model; it does not list every setting.

## 1. What changes and why

Until now the system was one search node: a web service that loads one FAISS index,
keeps waiting requests in a bounded queue, and runs one search at a time. In adaptive
mode it lowers or raises `nprobe` (how many clusters it searches) as it gets busier
or quieter. See the [project overview](overview.md) for that part.

One node has a fixed capacity. Real search systems run several copies of the same
service and put a **proxy** in front of them. Clients talk only to the proxy; the
proxy decides which copy handles each request.

This feature does exactly that:

- **Three search nodes**, each holding a full copy of the same index. A copy of a
  service is called a **replica**. The number of nodes is fixed; there is no
  autoscaling.
- **One proxy** that receives every search request and forwards it to one node.
- The node code stays the same, apart from small additions described in Section 7.

The project question grows from "how hard should a node search?" to "how hard should
each node search, **and** which node should get each request?"

```mermaid
flowchart LR
    Client[Client / experiment runner] -->|POST /search| Proxy
    Proxy -->|forward one request| N1[Node 1]
    Proxy -->|forward one request| N2[Node 2]
    Proxy -->|forward one request| N3[Node 3]
    N1 & N2 & N3 -.->|answer + health score| Proxy
    Proxy -.->|poll /status every 300 ms| N1 & N2 & N3
```

## 2. Vocabulary

| Term | Meaning here |
|---|---|
| Replica | One of the three identical search nodes |
| Proxy | The single entry point that chooses a node for each request and forwards it |
| Routing policy | The rule the proxy uses to choose a node |
| In-flight count | Searches the proxy has assigned to a node and is still handling |
| Health score | A 0-100 number the node computes about itself; higher means less pressure ([definition](health-and-control.md)) |
| Stale | A health score the proxy last updated more than 500 ms ago, by default |
| Data plane | The per-request path: receive, choose, forward, reply |
| Control plane | Background work: checking which nodes are alive and how healthy they are |

## 3. The journey of one request

1. The runner sends `POST /search` to the proxy. The request has the same format as
   when it goes directly to a node.
2. The proxy looks at its in-memory view of the three nodes and asks the routing
   policy to pick one.
3. The proxy adds one to that node's in-flight count and forwards the request
   unchanged.
4. The node queues and searches as before. Its response carries the node's cached
   health score in the headers when a score is available.
5. The proxy reads those headers and updates its view if the snapshot is newer.
   It returns the response to the runner and decrements the in-flight count when
   it finishes handling the request.
6. The proxy writes one log line: which node, why, how long the proxy itself took,
   and the outcome. The runner, proxy and node logs can be joined by `request_id`.

The response body already says which node answered (`node_id`), so the runner always
knows where its request went.

## 4. How the proxy knows how each node is doing

### What the node measures

Each node calculates its own health score. A ready node with health scoring
enabled starts at 100 and subtracts a weighted penalty based on queue occupancy,
recent p95 queue-plus-search time, the age of the oldest unfinished work, recent
budget misses, and recent errors.
With the default weights, a node whose queue is 25% full loses 7.5 points for
queue occupancy (`100 × 0.30 × 0.25`). The other four penalties work the same
way. See the [full formula](health-and-control.md#health-score-version-weighted-pressure-v1).

The proxy gets this score in two ways. The intervals below are defaults.

- **Search replies.** A background task on the node calculates and caches a health
  snapshot about every 100 ms. Searches that finish between refreshes can return
  the same score and sequence number in their headers.
- **`/status` polls.** About every 300 ms the proxy asks each node for its latest
  health sample and current readiness. This lets the proxy see a node recover
  even when it is getting zero searches.

The proxy keeps the snapshot with the highest sequence number it has accepted
for the current node run. It records when it accepted that snapshot on its own
clock. If the same snapshot arrives again, the timestamp stays the same. A score
is **fresh** if the proxy has a score and accepted it at most 500 ms ago.

### What the proxy counts

The proxy keeps a separate in-flight count for each node; number of requests sent to a node and not replied yet.
For example, one request might be running on serach node, two might be queued at the node, and one might still be on its way there. The proxy counts 4 in flight.

### Why not a shared registry such as Redis?

An early idea was for nodes to write their health into Redis and for the proxy to
read it. A registry is the right tool when nodes come and go, or when several proxies
need a shared view. Here there are three fixed nodes and one proxy, so a registry
would add a network hop, a delay before data reaches the proxy, and one more part
that can fail, without solving a problem we have. It becomes worth revisiting if the
system adds a second proxy or autoscaling.

## 5. Routing policies

- **Round robin (baseline).** Node 1, node 2, node 3, node 1, ... It ignores health
  completely. With equal nodes and steady traffic it is hard to beat; when one node
  is slower it keeps sending that node a third of the traffic anyway.
- **Health-aware "power of two choices" (our method).** Randomly sample two
  eligible nodes and compare them using the rule below.

Both policies route to nodes the proxy marks `up`. A node becomes `up` after
its `/status` reports `ready=true` and the proxy verifies its node ID and index
through `/config`. An `up` node can be busy or have a stale score. `up` means it
is eligible to receive searches.

### Health-aware routing with the default thresholds

```text
eligible = nodes with state "up"
if eligible is empty:
    return 503 no_available_node
if eligible has one node:
    choose that node
    stop

A, B = randomly sample two distinct eligible nodes

# !!! A score is fresh if it is refresehd within 500 ms. !!!
if btoh A and B's score are fresh:
    if A's score > B's score + 5:
        choose A and stop
    if B's score > A's score + 5:
        choose B and stop

# The scores are similar(within 5 points), or at least one is stale or missing.
if A's in-flight count < B's in-flight count:
    choose A
else if B's in-flight count < A's in-flight count:
    choose B
else:
    choose A  # first node sampled
```

Say the proxy samples A (health `68`, `1` in flight) and B (health `72`, `3` in
flight). With both scores fresh, A gets the request because the scores differ by
only 4 points and A has fewer outstanding searches. A's count goes up to `2` as
the proxy forwards the request. If a poll then reports `80` for B and the proxy
samples the same pair again while both scores are fresh, B gets the next request.
The new gap is 12 points, so the higher health score decides.

Why not simply "always pick the healthiest node"? Health information is always a
little old. A search takes 1-5 ms, so in 100 ms hundreds of requests can arrive.
If every one of them goes to the node that looked healthiest, that node overloads
before its score updates, and then all traffic jumps to another node. This is called
**herding**. Comparing just two random nodes spreads the load while still avoiding
bad nodes. The technique is common in production proxies (Envoy, Linkerd, Finagle)
and well studied for stale information.

## 6. When things go wrong

| Situation | What the proxy does |
|---|---|
| A node's queue is full | The node answers `503 queue_full` and the proxy passes it back. Later health snapshots can reflect the queue pressure and rejection |
| A node crashes | The connection is refused; the proxy marks it **down** at once and stops routing to it |
| A node stops answering polls | After 3 failed polls in a row it is marked down. Fast failures take roughly 0.6 to 0.9 seconds to detect |
| A node hangs mid-request | After 2 s the proxy returns `504` to the client |
| A node restarts | Its process ID (`service_run_id`) changes; the proxy re-checks that it loaded the same index before routing to it again |
| No node is available | The proxy answers `503 no_available_node` immediately |

**The proxy never retries.** One client request means at most one search, which
keeps the experiment accounting simple and avoids extra load during overload.
**The proxy has no queue of its own.** Waiting happens only in node queues, so delay
is easy to attribute, and overload shows up as rejections instead of hidden waiting.

## 7. What changes in the existing search node

Very little. The node:

- keeps a cached copy of its health score, refreshed every 100 ms;
- adds health headers (`X-Node-Health`, `X-Node-Health-Seq`, `X-Node-Run-Id`) to
  every `/search` response;
- accepts `--node-id`, `--host`, `--port` on the command line, so three containers
  can share one YAML file;
- gets a Dockerfile.

The queue, search worker, controller and API contract stay the same.

## 8. Two control loops

The system now has two independent decision makers:

- each **node** adjusts its own `nprobe` from its own pressure (adaptive mode), and
- the **proxy** adjusts where traffic goes from node health.

They can help each other (routing away from a busy node lets it recover its
`nprobe`) or work against each other (both react to the same pressure and
over-correct). The experiments compare all four combinations:

| | Fixed `nprobe` nodes | Adaptive `nprobe` nodes |
|---|---|---|
| **Round robin** | Baseline 1: no adaptation anywhere | Baseline 2: local adaptation only |
| **Health routing** | Routing adaptation only | Both loops together |

## 9. Where it runs

The same Docker images run in two places:

- **Laptop (development).** Docker Compose starts three nodes and the proxy. Good for
  checking that routing, failure detection and logging work. Not used for final
  numbers: all processes share the laptop's CPU cores, so "equal" nodes are not truly
  equal.
- **Azure (experiments).** Five small VMs in one private network: three nodes, one
  proxy, one runner. Each node gets its own machine and the load generator does not
  compete with the system it measures. Terraform creates and destroys the whole
  setup with one command. Each VM shuts itself down at night and a budget alert
  emails at 50/80/100% of the monthly credit.

```mermaid
flowchart LR
    subgraph Azure[Azure private network]
        R[Runner VM] -->|POST /search| P[Proxy VM]
        P --> N1[Node VM 1] & N2[Node VM 2] & N3[Node VM 3]
        B[(Blob storage: index files)] -.->|download once| N1 & N2 & N3
    end
```

## 10. How this maps to industry

| Our piece | Industry equivalent |
|---|---|
| Fixed node list in proxy config | Envoy "static cluster" |
| Polling `/status` | Active health checks (Envoy, HAProxy, Kubernetes probes) |
| Health headers on responses | Backend load reports (gRPC/Envoy ORCA, HAProxy agent-check) |
| Marking a node down on a refused connection | Passive outlier detection |
| Power of two choices | Envoy `LEAST_REQUEST`, Linkerd and Finagle load balancers |
| No proxy queue, return 503 | Backpressure / load shedding |
| Go proxy | Go is the usual language for custom infrastructure (Kubernetes, etcd, Traefik) |
| Terraform | Standard infrastructure-as-code tool |

## 11. Not decided yet

- **Experiment scenarios** (for example, one slower node, a node crash): decided once
  the proxy runs.
- **Experiment runner**: sends traffic to the proxy on a fixed schedule, records
  every response and computes recall afterwards. Designed separately.
- **Live dashboards** (Prometheus and Grafana): optional, for presentations only.
