# Vector Database Course Project

## Contents

- [1 Project Overview](#1-project-overview)
- [2 Project Topic Requirements and Expectations](#2-project-topic-requirements-and-expectations)
- [3 Dataset Requirement](#3-dataset-requirement)
- [4 Project Proposal (15%)](#4-project-proposal-15)
  - [4.1 Proposal Report – 5%](#41-proposal-report--5)
  - [4.2 Proposal Presentation – 10%](#42-proposal-presentation--10)
- [5 Final Project (35%)](#5-final-project-35)
  - [5.1 Final Presentation – 15%](#51-final-presentation--15)
  - [5.2 Final Report – 20%](#52-final-report--20)
- [A Suggested Project Topics](#a-suggested-project-topics)
  - [A.1 Advanced Vector Indexing Methods](#a1-advanced-vector-indexing-methods)
  - [A.2 Integrating Vector Search into a Relational Database](#a2-integrating-vector-search-into-a-relational-database)
  - [A.3 Distributed Vector Indexing and Search](#a3-distributed-vector-indexing-and-search)
  - [A.4 Cloud-Based and Elastic Vector Database](#a4-cloud-based-and-elastic-vector-database)
  - [A.5 Filtered Vector Indexing](#a5-filtered-vector-indexing)
  - [A.6 Adaptive Quantization for Vector Search](#a6-adaptive-quantization-for-vector-search)
  - [A.7 Cache-Aware Vector Search](#a7-cache-aware-vector-search)
  - [A.8 Multi-Vector Indexing and Search](#a8-multi-vector-indexing-and-search)
  - [A.9 Student-Proposed Topic](#a9-student-proposed-topic)
- [B Approved Datasets and Dataset Sources](#b-approved-datasets-and-dataset-sources)
  - [B.1 Approved Datasets](#b1-approved-datasets)
  - [B.2 Dataset Sources](#b2-dataset-sources)

## 1 Project Overview

The course project gives students an opportunity to design, implement, and evaluate a non-trivial system or technique related to **vector databases and vector search**.

Students may work in groups of **two to three students**. The project should go beyond simply calling an existing vector-search library or building an application on top of an existing vector database. Students are expected to investigate a meaningful **algorithmic or systems problem**, develop or integrate a solution, and quantitatively evaluate its behavior.

The project accounts for **50% of the final course grade**:

- **Proposal – 15%**
  - In-class presentation: **10%**
  - One-page proposal report: **5%**
- **Final Project – 35%**
  - In-class presentation: **15%**
  - Final report: **20%**

The primary objective of the project is to demonstrate the ability to formulate a vector-database problem, understand related approaches, design and implement a solution, and evaluate the solution using a sound experimental methodology.

## 2 Project Topic Requirements and Expectations

The project must contain a sufficiently substantial **systems, algorithmic, or experimental** component. Simply using an existing vector database to build an application or RAG system is **not sufficient** unless the project investigates a concrete vector-database problem.

A suitable project should:

- Identify a clear and meaningful technical problem related to vector databases or vector search.
- Study and discuss relevant existing approaches before proposing or selecting a solution.
- Include a non-trivial implementation, system design, algorithmic contribution, or controlled experimental investigation.
- Include a quantitative evaluation with appropriate metrics, datasets, and experimental variables.
- Compare against at least **two meaningful baselines or alternative approaches**. For example, an indexing project may compare **IVF, HNSW, and the proposed approach**.
- Analyze the resulting trade-offs and explain why the observed behavior occurs.

Students may select one of the suggested topics in Appendix A, refine one of them, or propose another topic of comparable technical depth with instructor approval.

A successful course project does **not** need to invent an entirely new vector-indexing algorithm or outperform state-of-the-art systems. Unexpected or negative results are acceptable when they are properly investigated and lead to meaningful technical insights.

## 3 Dataset Requirement

The evaluation of **all projects must use at least five distinct vector dataset families** from the approved list in Appendix B.

Different sizes or variants of the same dataset count as **one dataset family**. For example, **GloVe-100 and GloVe2.2M count as one dataset, not two**. Similarly, SIFT1M and SIFT10M count as one SIFT dataset family.

Students are encouraged to select datasets with different **sizes, dimensionalities, domains, and vector distributions** so that conclusions are not specific to a single workload.

For very large datasets, students are **not required to use the full dataset**. Reasonable subsets such as 1M, 5M, or 10M vectors may be used depending on available computing resources. However, all competing methods in an experiment must use the **same dataset subset, queries, and ground truth**.

## 4 Project Proposal (15%)

Students must submit a **one-page proposal** and give an in-class proposal presentation.

All written project reports must use the official **Association for Computing Machinery (ACM) proceedings template**. Students may use either of the following official template sources:

- Overleaf ACM SIG Proceedings Template:
  <https://www.overleaf.com/latex/templates/association-for-computing-machinery-acm-sig-proceedings-template/bmvfhcdnxfty>
- ACM Proceedings Template:
  <https://www.acm.org/publications/proceedings-template>

Students should use the ACM conference proceedings format consistently for both the proposal report and the final report.

### 4.1 Proposal Report – 5%

The proposal must not exceed **one page** and should include:

- **Problem Statement:** Clearly and concisely identify the problem the project aims to address.
- **Motivation and Relevance:** Explain why the problem is important for vector databases or vector-search systems.
- **Related Approaches:** Briefly summarize existing approaches and explain how the proposed project differs from simply applying an existing implementation.
- **Proposed Approach:** Describe the proposed algorithm or system at a high level, including its major components.
- **Evaluation Plan:** Identify the planned datasets, baselines, metrics, and experimental variables. The proposal must identify at least **five dataset families** from the approved dataset list and at least **two meaningful baselines or alternative approaches**.
- **Anticipated Difficulties:** Identify the major technical challenges expected during implementation and evaluation.

### 4.2 Proposal Presentation – 10%

Each group will have approximately **5 minutes** and may use at most **5 slides**. (subject to change when we get the number of students in the class after DNE)

A recommended structure is:

- **1–2 slides:** Problem, background, and motivation
- **1–2 slides:** Proposed approach and methodology
- **1 slide:** Evaluation plan and anticipated difficulties

The presentation must include at least **one original figure** illustrating the proposed system or algorithm.

The figure should show, where appropriate:

- Major components
- Inputs and outputs
- Data flow
- Index structure
- Query workflow
- Interactions among components

## 5 Final Project (35%)

### 5.1 Final Presentation – 15%

Each group will give a **10-minute presentation** using at most **8 slides**. (subject to change when we get the number of students in the class after DNE)

The presentation should contain:

- **Problem Statement – approximately 1 slide.**
  Clearly state the technical problem addressed by the project.
- **Proposed Solution – approximately 2–3 slides.**
  Describe the algorithm, system architecture, and major design decisions.
- **Implementation – approximately 1 slide.**
  Explain how the system was actually implemented and identify the major software components.
- **Evaluation – approximately 2–3 slides.**
  Present quantitative results, comparisons with baselines, and important system trade-offs.

The presentation should focus primarily on the project’s **technical contribution and experimental findings**, rather than repeating general background material.

### 5.2 Final Report – 20%

The final report must not exceed **six pages**, excluding references. An appendix may be used for supplementary material.

The report is expected to be of **publication-level quality**. This means that the writing should be clear and technically precise, the figures and tables should be carefully prepared, the methodology and experimental setup should be described in sufficient detail, and the results should be presented and analyzed professionally. The report should be free of typographical, grammatical, formatting, and presentation issues.

The report must use the official **ACM proceedings template** specified above and should contain the following components:

1. **Problem and Motivation**
   Clearly define the problem and explain why it is important.

2. **Related Approaches**
   Describe the most relevant existing techniques and explain how the proposed project relates to them. Students are expected to **cite relevant prior work** and use these citations to support the discussion of existing approaches, baselines, and design choices.

3. **System Design / Proposed Solution**
   Provide a detailed description of the proposed solution.
   The report must contain an **original system architecture or algorithm figure** showing the major components and their interactions.

4. **Implementation**
   Describe how the system was implemented.
   The report should identify the major modules, classes, functions, and external libraries used.
   An **implementation-level figure** showing the organization and interactions of major software components is required.
   All figures must accurately represent the students’ actual implementation and must be created by the students.

5. **Experimental Evaluation**
   Every project must contain a **quantitative experimental evaluation**.
   At least **three distinct approved dataset families** must be evaluated.
   Each project must include at least **two meaningful baselines or alternative approaches** for comparison. For example, an indexing project may compare **IVF, HNSW, and the proposed approach**. Other appropriate algorithms, systems, configurations, or design alternatives may be used as baselines depending on the project.
   Experiments must compare the proposed approach against these baselines across multiple datasets and important system parameters rather than reporting only a single configuration or isolated result.
   Depending on the project, appropriate metrics may include:

   - Recall@k
   - Query latency
   - Median and tail latency
   - Queries per second (QPS) / throughput
   - Index construction time
   - Index size
   - Memory consumption
   - Storage consumption
   - CPU/GPU utilization
   - Network communication
   - Number of distance computations
   - Scalability with dataset size
   - Scalability with number of servers
   - Resource utilization
   - Cloud cost

   Students should select metrics appropriate to the research question rather than attempting to report every metric.
   Experiments must vary important system parameters rather than reporting only a single configuration.
   For approximate search, students should report **recall together with performance**. Reporting latency or throughput alone is generally insufficient because an ANN algorithm can trivially improve performance by returning less accurate results.

6. **Analysis and Lessons Learned**
   Students must explain **why** the observed results occur.
   The report should discuss:

   - Performance trade-offs
   - Unexpected behavior
   - Strengths and limitations
   - Situations in which the proposed method works particularly well or poorly

   Include **2–4 project-specific technical lessons learned**, supported by evidence from the implementation or experiments.

7. **Contribution Table**
   For team projects, the final report must include a **contribution table** that clearly states the contribution of each team member. The table should identify the major responsibilities of each member, such as system design, implementation, experiments, analysis, figures, and report writing.
   All team members are expected to make a meaningful technical contribution. If substantial imbalances in contribution are identified, individual grades may be adjusted accordingly.

8. **Availability and Reproducibility**
   The report must provide a link to the project’s GitHub repository.
   The repository must contain:

   - Source code
   - A clear README
   - Build and installation instructions
   - Dependency information
   - Instructions for running the system
   - Scripts for reproducing the major experiments

   A **Docker environment or automated installation script** is strongly recommended.

## A Suggested Project Topics

The following topics are suggestions rather than fixed assignments. Students may refine these topics or propose another vector-database project of comparable technical depth with instructor approval.

### A.1 Advanced Vector Indexing Methods

Design, implement, extend, or experimentally investigate an advanced vector indexing technique.

The project may focus on **cluster-based indexing**, **graph-based indexing**, or a combination of both. Possible directions include:

- Improved clustering or centroid-selection methods
- Hierarchical or adaptive clustering
- Graph construction and pruning
- Improved graph traversal
- Hybrid graph/cluster indexes
- Workload-aware indexing
- Memory- or storage-efficient indexing
- Dynamic index construction or maintenance

Students should investigate questions such as:

- How does the proposed technique organize the vector space?
- How does it differ from standard approaches such as IVF or HNSW?
- What are the trade-offs among **recall, query latency, throughput, index construction time, and memory usage**?
- Under what types of datasets or workloads does the proposed approach perform well or poorly?

The implementation must be compared with at least two meaningful baselines or alternative approaches.

### A.2 Integrating Vector Search into a Relational Database

Extend an open-source relational database system with vector-search functionality.

Possible systems include **DuckDB, PostgreSQL, SQLite**, or another suitable open-source DBMS.

The project may introduce:

- A vector data type
- Vector similarity operators
- A vector index
- Vector-aware physical operators
- Vector-aware query optimization
- Integration between structured predicates and ANN search

For example:

```sql
SELECT *
FROM products
WHERE category = 'camera'
ORDER BY cosine_distance(embedding, query_vector)
LIMIT 10;
```

An important research question is how relational operators and vector-search operators should interact. Students may investigate strategies such as:

- Filtering before vector search
- Filtering after vector search
- Adaptive execution
- Cost-based selection between alternative plans
- Joint relational/vector indexes

The evaluation should compare the proposed design against at least two meaningful baselines, such as alternative execution strategies, existing vector extensions, or standalone vector-search approaches.

### A.3 Distributed Vector Indexing and Search

Design and implement a vector-search system in which the vectors and indexes are distributed across multiple machines or server processes.

The project should investigate how an index can be **partitioned across nodes**.

For a cluster-based index, possible questions include:

- How should clusters be assigned to nodes?
- Should popular clusters be replicated?
- How should queries be routed?
- How can load imbalance between clusters be reduced?

For a graph-based index, possible questions include:

- How should the graph be partitioned?
- How should cross-partition edges be maintained?
- When should a search move between servers?
- How does partitioning affect recall and communication overhead?

The system should address several of the following:

- Index partitioning
- Query routing
- Distributed top-k aggregation
- Load balancing
- Network communication
- Replication
- Fault tolerance
- Data redistribution

Students should compare alternative partitioning or routing strategies and analyze their advantages and disadvantages.

The evaluation should demonstrate how the system behaves as the **dataset size, query workload, and/or number of servers increases**.

### A.4 Cloud-Based and Elastic Vector Database

Design a simplified **cloud vector-database service** capable of dynamically allocating resources according to workload demand.

A possible architecture consists of multiple vector-search workers behind a request router or load balancer.

Possible research directions include:

- Horizontal scaling of vector-search servers
- Query scheduling
- Load balancing
- Autoscaling
- SLO-aware resource allocation
- Multi-tenant vector search
- Index placement
- Index replication
- Index migration
- Handling bursty workloads
- Balancing performance and cloud cost

For example, a system may monitor query arrival rate, CPU utilization, and query latency and automatically decide when to add or remove vector-search workers.

Students should investigate questions such as:

- When should the system scale up or scale down?
- What metrics should trigger scaling?
- How expensive is index loading or migration?
- Can scaling happen quickly enough to handle workload changes?
- What are the trade-offs among latency, throughput, resource utilization, and monetary cost?

The evaluation should include **changing workloads** rather than only a fixed query rate.

### A.5 Filtered Vector Indexing

Design and evaluate an indexing technique for **filtered approximate nearest-neighbor search**.

In many practical vector-database workloads, a query contains both a vector similarity condition and structured predicates. For example:

```sql
SELECT *
FROM images
WHERE country = 'Canada'
  AND year >= 2024
ORDER BY distance(embedding, query_vector)
LIMIT 10;
```

A conventional ANN index may perform poorly when filters significantly reduce the set of valid vectors.

Students may investigate approaches such as:

- Pre-filtering
- Post-filtering
- Graph-based filtered indexes
- Partitioning vectors by attributes
- Filter-aware graph construction
- Filter-aware graph traversal
- Multiple indexes for different predicates
- Adaptive execution based on filter selectivity
- Range-filtered vector search
- Multi-label filtering

The project should examine how performance changes with **filter selectivity**. For example, queries may select 50%, 10%, 1%, 0.1%, or 0.01% of the database.

Important evaluation metrics may include:

- Recall@k
- Query latency
- Throughput
- Number of distance computations
- Index size
- Memory consumption
- Index construction time

Datasets containing labels or metadata, such as **YFCC, YouTube-8M, and LAION**, are particularly appropriate for this topic.

### A.6 Adaptive Quantization for Vector Search

Design and evaluate a vector-search system that uses **quantization** to reduce memory consumption and accelerate distance computation. Rather than applying the same representation to every vector, the project should investigate whether different parts of the vector space should use different quantization strategies or precisions.

Possible directions include:

- Compare different quantization methods, such as scalar quantization, product quantization (PQ), optimized product quantization (OPQ), or other compressed representations.
- Use **different quantization precision for different clusters**. For example, dense or difficult clusters may retain higher precision while well-separated clusters use more aggressive compression.
- Develop a policy for selecting quantization precision based on cluster size, variance, density, query frequency, or another measurable property.
- Combine quantized ANN search with **full-precision reranking**: use the compressed representation to generate candidates, then rerank the best candidates using the original vectors.
- Investigate the trade-off between compression ratio, search speed, memory usage, and recall.

A useful design question is whether all vectors should receive the same storage and computation budget. An adaptive method may spend more bits on difficult regions of the vector space while compressing easier regions more aggressively.

The evaluation should compare at least two quantization or non-quantized baselines and vary important parameters such as quantization precision, number of clusters, and reranking candidate-set size. Important metrics may include **Recall@k, query latency, throughput, index size, memory consumption, compression ratio, and reranking overhead**.

### A.7 Cache-Aware Vector Search

Design and evaluate a **cache-aware vector-search system** that reduces expensive accesses to vectors, posting lists, graph neighborhoods, or other index structures. This topic is particularly relevant when the complete index cannot remain in fast memory and part of the data must be fetched from slower storage or a lower tier of the memory hierarchy.

Students should implement and compare multiple cache replacement policies, including:

- **LRU (Least Recently Used)**
- **LFU (Least Frequently Used)**
- **Random replacement**

The project should evaluate both **uniform and skewed query workloads**. A skewed workload may, for example, follow a Zipf-like distribution in which some clusters, graph regions, or query destinations are accessed much more frequently than others.

Possible items to cache include:

- Frequently accessed IVF posting lists or clusters
- HNSW graph neighborhoods
- Frequently accessed vectors or vector blocks
- Search metadata or partial query results

Students should investigate how cache size and workload locality affect search performance. The evaluation should vary the cache capacity and query distribution and should report metrics such as **cache hit rate, query latency, tail latency, throughput, and the number of storage or memory-tier accesses**. Where applicable, the project should also compare cold-cache and warm-cache behavior and discuss the overhead of maintaining each cache policy.

### A.8 Multi-Vector Indexing and Search

Design and evaluate a system for **multi-vector indexing and retrieval**, where a single logical object—such as a document, image, or record—is represented by multiple embedding vectors rather than one vector.

One approach is to index document subvectors directly using an ANN structure such as **IVF or HNSW**. Students should investigate how candidate documents are generated and how scores from multiple subvectors are combined.

Possible directions include:

- Index document subvectors using IVF, HNSW, or another ANN index.
- Compare different multi-vector candidate-generation and scoring methods.
- Use ANN search directly over the subvectors and aggregate the returned subvector matches into document-level candidates.
- Compress or aggregate the multiple vectors of each document into a **single representative vector**, use a conventional single-vector ANN index for candidate generation, and then perform **exact multi-vector reranking** over the candidate documents.
- Compare **approximate multi-vector search with exact multi-vector search and with a single-vector retrieval baseline**.
- Study how performance changes with the **number of vectors per query or per document**.

The project should explicitly define the document-level similarity function. For example, a late-interaction design may compute matches between query subvectors and document subvectors and then aggregate those scores into a final document score.

The evaluation should study the trade-offs among **candidate-generation cost, reranking cost, recall or ranking quality, query latency, throughput, memory usage, and index size**. Important experimental variables may include the number of document subvectors, number of query subvectors, ANN search parameters, candidate-set size, and the amount of compression used during first-stage retrieval.

### A.9 Student-Proposed Topic

Students are encouraged to propose their own project related to:

- Vector indexing
- Approximate nearest-neighbor search
- Vector query processing
- Distributed vector databases
- Cloud vector databases
- Filtered vector search
- Vector index maintenance
- Vector storage
- Hybrid relational/vector systems
- Other related systems topics

The project must contain a sufficiently substantial **systems, algorithmic, or experimental** component.

Simply using an existing vector database to build an application or RAG system is **not sufficient** unless the project investigates a concrete vector-database problem.

## B Approved Datasets and Dataset Sources

The following dataset families are approved for the project evaluation. Different sizes or variants of the same family count as one dataset family.

### B.1 Approved Datasets

| #  | Dataset Family | Examples / Notes |
| -- | -------------- | ---------------- |
| 1  | SIFT | SIFT1M, SIFT10M, and larger BigANN variants |
| 2  | GIST | GIST1M |
| 3  | Deep | Deep1M, Deep10M, Deep100M |
| 4  | GloVe | GloVe-100 or GloVe2.2M |
| 5  | Tiny | Tiny5M-384 |
| 6  | MSong | MSong-420 |
| 7  | Cohere | Cohere Wikipedia embeddings |
| 8  | YFCC | YFCC10M / YFCC10M with labels |
| 9  | YouTube-8M | YouTube-8M / YT5M variants |
| 10 | LAION | LAION embeddings or appropriately sized subsets |
| 11 | SPACEV | Microsoft SPACEV and smaller subsets |
| 12 | Text-to-Image | Yandex Text-to-Image dataset |

### B.2 Dataset Sources

1. **SIFT / GIST / Tiny / MSong / Deep / GloVe benchmark collections:**
   <https://www.cse.cuhk.edu.hk/systems/hash/gqr/datasets.html>
2. **SIFT and GIST (TEXMEX):**
   <http://corpus-texmex.irisa.fr/>
3. **Deep1B / Deep benchmark information:**
   <https://github.com/tensorflow/datasets/blob/master/docs/catalog/deep1b.md>
4. **Stanford GloVe:**
   <https://nlp.stanford.edu/projects/glove/>
5. **Cohere Wikipedia embeddings:**
   <https://huggingface.co/datasets/CohereLabs/wikipedia-2023-11-embed-multilingual-v3>
6. **YFCC10M / BigANN filtered-search benchmark:**
   <https://github.com/harsha-simhadri/big-ann-benchmarks/blob/main/neurips23/README.md>
7. **YouTube-8M:**
   <https://research.google.com/youtube8m/download.html>
8. **LAION datasets:**
   <https://laion.ai/projects/>
9. **SPACEV:**
   <https://github.com/ashvardanian/SpaceV>
10. **Text-to-Image / BigANN dataset definitions:**
    <https://github.com/harsha-simhadri/big-ann-benchmarks/blob/main/benchmark/datasets.py>
