# Offline Preparation and Calibration

Status: design for the first implementation. Data interpretation and the FAISS interfaces below have been checked locally. Full index building and calibration remain development work.

Implementation update (2026-11-15): `prepare` and `build` are implemented for
SIFT1M, including checksum-linked stages, exact verification and shared-core
save/reload/full-probe checks. Real SIFT1M service integration has passed; see
[validation](../validation/sift1m-service-check.md). `calibrate` and `select`, and
Deep1M/GloVe preparation/build adapters, remain planned. The complete workflow
below is the design contract; not all four commands are executable yet.

Start with the [project overview](overview.md). Teammates can read Sections 1–3 to understand the workflow. Coding agents should also read Sections 4–7 for file formats, configuration, module responsibilities, and checks.

## 1. Purpose and deliverables

Our service adjusts `nprobe`: the number of IVF clusters searched for a query. Before running that service, we need a saved index and measurements showing how `nprobe` affects accuracy and search time.

This subsystem produces five things for each dataset:

| Deliverable | What it tells us | Used by |
|---|---|---|
| Dataset description and validation report | Which files we used, what distance means, and whether the supplied answers match | All subsystems |
| Saved query split | Which queries may be used to choose settings, and which are reserved for final evaluation | Calibration and runner |
| Saved IVF-Flat index and index manifest | Exactly what the service will search and how to load it | Search core and service |
| Calibration records and summary | Recall@10 and single-query search time at each tested `nprobe` | Candidate selection and later analysis |
| Candidate selection | Which `nprobe` values the search controller may use, and why | Service configuration |

We reuse supplied ground truth after checking it. We do not generate answers for every query again. We use the full base dataset; removing base vectors would invalidate the supplied answers.

Data preparation and index building may run on another teammate's computer. Official timing calibration must run on the designated experiment computer, with the same software and search-thread configuration as the online experiments. Development measurements must be labeled separately.

This subsystem does not choose request rates, HTTP deadlines, queue capacity, or the search controller's latency thresholds, window, interval, cooldown, and initial setting. Those require service experiments with a runner. Direct search time does not include HTTP or queueing.

## 2. Data we will use

**Base vectors** are the searchable collection. **Queries** are the vectors we search for. **Ground truth** lists the correct neighbor IDs for each query. **Training vectors** are used to learn the IVF clusters; they are separate from queries used to choose or evaluate settings.

The [dataset inventory](../datasets.md) identifies the downloaded files and archive checksums.

| Profile | Base / dimension | Queries | Search definition | Index-training source |
|---|---|---:|---|---|
| `sift1m` | 1,000,000 / 128 | 10,000 | L2, no normalization | `sift_learn.fvecs` |
| `deep1m` | 1,000,000 / 256 | 1,000 | L2, no normalization | `deep1M_learn.fvecs` |
| `glove100` | 1,183,514 / 100 | 10,000 | Inner product after unit normalization | Sample from HDF5 `train` |

For GloVe, HDF5 `train` contains the searchable base, not a separate IVF training set. HDF5 `test` contains queries; `neighbors` contains ground truth. Normalize base vectors, index-training vectors, and queries consistently. Keep exported queries in their original form so that the shared search core applies normalization exactly once.

### Verification performed before writing this design

On 2026-10-25, exact search over the full base matched all ten supplied neighbor IDs for each of 32 sampled calibration queries in **each** dataset. The checks support L2 for Deep1M; cosine search differed on three sampled queries. GloVe matched normalized inner product, while raw L2 did not.

All base/query vectors were finite, all supplied neighbor IDs were in range, and the first ten ground-truth IDs were distinct in every row. SIFT and Deep training files also contained finite vectors. GloVe had no zero-length base or query vectors.

CPU FAISS also passed a small IVF-Flat check: per-call `SearchParametersIVF(nprobe=8)` left the index's default unchanged, and saving/reloading preserved results. These are correctness checks, not performance calibration or proof that every supplied answer is correct.

## 3. Workflow

```mermaid
flowchart TD
    A[Read and check downloaded data] --> B[Save query split and verify answers]
    B --> C[Build and save one index]
    C --> D[Measure several nprobe values]
    D --> E[Select allowed nprobe values]
    E --> F[Hand files to service and runner]
```

### 3.1 Read and check downloaded data

Read the dataset through its profile, without modifying source files. Preserve base row order: result ID `42` must refer to original base row 42, counting from zero.

Check dimensions and expected counts from Section 2, every vector's finite values, ground-truth shape and ID range, and distinct IDs in the first ten answers. For unit normalization, reject zero-length vectors. Validate separate training vectors as well. Calculate source-file SHA-256 checksums.

**Output:** source identities, dimensions, counts, search definition, and structural-check results, later saved in the prepared dataset directory.

**Complete when:** every required check passes. A malformed file or mismatched count stops preparation; do not silently skip rows, change IDs, or substitute another file.

### 3.2 Save the query split and verify answers

Split query IDs once. Use 20% for calibration and the remaining 80% for evaluation. This gives 2,000/8,000 queries for SIFT and GloVe, and 200/800 for Deep. These are initial project choices, not claims about statistical sufficiency.

Use NumPy `Generator(PCG64(seed))` to permute all query IDs, take the first `floor(query_count * calibration_fraction)` for calibration, and sort each resulting ID list. Save the lists; downstream code reads them instead of generating a new split. Query IDs always refer to original query rows, including when a query is sent repeatedly.

From calibration IDs, sample `verification.sample_count` IDs without replacement using `verification.seed` (defaults: 32 and 20261027). Search the full base exactly at the declared distance and compare against supplied top-ten answers. This is a small check of data interpretation. Do not use evaluation-query recall to choose settings.

If IDs differ, inspect scores and possible equal-distance neighbors before declaring the source invalid. Save both ID lists and scores. A distance-equivalent result may pass with an explicit tie note; an unexplained difference fails preparation. Section 6 defines this check.

**Output:** raw query vectors, supplied top-ten answer IDs, saved calibration/evaluation IDs, and the validation report.

**Complete when:** both query sets are nonempty, disjoint, cover all queries, preserve query-to-answer mapping, and all sampled exact checks pass or have documented distance-equivalent ties. Then write the prepared dataset manifest.

### 3.3 Build and save the index

Build one CPU IVF-Flat index for the prepared dataset. `nlist` is the number of clusters learned during index construction; `nprobe` is how many of them a later search examines. Keep `nlist` fixed across fixed nprobe mode and adaptive nprobe mode comparisons.

The initial build recipe is `nlist=1024`, 65,536 training vectors, one training run, and 20 training iterations. Sample training rows without replacement from the source in Section 2. Save their row IDs and the training seed. These settings are a starting recipe; they have not been performance-tuned. Do not implement a broad index-parameter search.

Apply the shared preprocessing, learn clusters using the declared distance, and add **all** base rows in original order. Add in blocks to avoid retaining another full transformed base matrix. Never train on calibration/evaluation query vectors.

Save the index, reload it through the shared search core, and search the saved verification queries before and after saving, using `nprobe=min(8,nlist)`. Validate the index manifest against the loaded index. Also search every cluster (`nprobe=nlist`) for these queries and compare against exact search, allowing only the distance-equivalent ties described above.

**Output:** `index.faiss`, the service-compatible `index-manifest.json`, training row IDs, and build/check results.

**Complete when:** the loaded index is trained, contains the full base count, has the expected metric/dimension/cluster count, preserves results across saving, and passes the `nprobe=nlist` check. Its file checksum becomes its stable `index_id`.

Share this saved index. Rebuilding with the same seed is useful for development but is not a substitute for using the same index in comparisons.

### 3.4 Measure accuracy and search time

Load the saved index and use **all calibration queries**. Start with powers of two from 1 through `nlist`, including `nlist` if it is not a power of two. All settings search the same queries through the same shared search core used online.

Run one query at a time in one persistent search thread. Set native thread options before numerical imports and set FAISS's thread count inside that thread, as the service does. Prepare query vectors before timing. Time only the complete `SearchCore.search` call using `perf_counter_ns()`; calculate recall and write records afterward.

Run three measurement rounds. For each round, shuffle the order of tested `nprobe` values and create one shuffled query order used by every value. Save the actual orders. Before each value, perform 128 unmeasured searches, cycling through that round's calibration query order if needed. Keep all warm-up results out of summaries.

Record returned IDs, Recall@10, and duration for each measured call. Recall@10 is the number of distinct returned IDs in the supplied top ten, divided by ten. Fewer than ten returned neighbors still use denominator ten. Unexpected search errors fail the run; do not remove failures and summarize the remainder as complete.

Report mean recall across queries using the first round; later rounds provide repeated timing measurements and must reproduce the same returned IDs. An unexpected difference stops the run for investigation. Report pooled timing median/p95 and each round's median/p95 so that variation remains visible. Use nearest-rank percentiles: sorted position `ceil(p * count)`, counting from one.

**Output:** complete per-query records, saved execution orders, summary tables, and machine/software/thread information.

**Complete when:** every calibration query has one record for every tested value in every round, records have valid results and durations, and summaries can be regenerated from them. A timing run is eligible for official use only when run on the designated experiment computer with the intended service search configuration.

### 3.5 Select candidates and hand over the results

Choose a minimum **mean** Recall@10, record its rationale, and apply it to the calibration summary. This target is an explicit project decision; there is no default 90% requirement.

By default, retain every tested `nprobe` meeting the target. An explicitly supplied shorter list may remove redundant settings, but every retained value must have been measured and must meet the target. Save the exclusions and reasons. Do not infer an unmeasured setting's recall by interpolation.

For example, suppose the following measurements and target were chosen:

| `nprobe` | Mean Recall@10 | Median search time | Decision at a 90% target |
|---:|---:|---:|---|
| 4 | 84% | 2 ms | Exclude |
| 8 | 91% | 3 ms | Keep |
| 16 | 96% | 5 ms | Keep |
| 32 | 98% | 9 ms | Keep |

These hypothetical results produce `candidate_nprobes=[8,16,32]`. They do not choose the initial setting or any service-latency threshold.

**Output:** selected values, target, measured recall for each value, exclusions/reasons, and references to the exact dataset, split, index, and calibration run.

**Complete when:** the selection refers to a complete calibration run and every candidate passes the target. No passing values is a failed selection. One passing value is a valid quality result but leaves no adaptive choice; flag this explicitly. Small timing/recall differences should also be called out rather than presented as evidence that adaptation will help.

The quality target applies to the calibration mean, not every query or every future workload. The runner must calculate actual recall again. Freeze selections before final evaluation; changing an index or query split requires recalibration.

## 4. Files and data contracts

Keep generated files under gitignored `assets/derived/`. Commit code, configuration, and small written findings; share large artifacts separately with checksums. Each stage uses a fresh output directory and refuses to overwrite an existing one.

```text
<dataset>/
  prepared/
    stage.json, dataset.json, splits.json, validation.json
    queries.npy, ground-truth-top10.npy
  index/
    stage.json, index.faiss, index-manifest.json
    training-ids.npy, checks.json
  calibration/<run>/
    stage.json, orders.json, measurements.jsonl
    summary.csv, round-summary.csv
  selection/<run>/
    stage.json, selection.json
```

All JSON files use `schema_version=1`; reject unsupported versions. Paths inside an output manifest are relative to its directory. Arrays use `.npy` with `allow_pickle=False`. JSON numbers must be finite.

| File | Required content |
|---|---|
| `stage.json` | Stage name, UUID `stage_id`, status (`running`, `complete`, `failed`), UTC start/end, resolved configuration, upstream stage IDs and file checksums, output checksums, source revision/dirty flag, environment, nullable failure reason |
| `dataset.json` | `dataset_id`, profile, source paths/checksums/roles, dimension, base/query/training counts, metric, normalization, `id_mapping=base_row_zero_based`, query and answer file paths/checksums |
| `queries.npy` | Raw float32 array `(query_count, dimension)` in original row order; no stored normalization |
| `ground-truth-top10.npy` | Int64 array `(query_count, 10)`, first ten supplied IDs in supplied order |
| `splits.json` | `split_id`, `dataset_id`, seed, fraction, sorted unique `calibration_ids` and `evaluation_ids` |
| `validation.json` | Structural checks, verification query IDs, metric, exact/supplied IDs and scores, per-query verdict/tie note, overall pass/fail |
| `index-manifest.json` | Exactly the required index fields in [online service Section 6](online-search-service.md#6-input-artifacts-and-configuration) |
| `training-ids.npy` | Int64 row IDs into the declared training source, in the order passed to training |
| `checks.json` | Training source/settings, trained/count/type checks, save/reload check, `nprobe=nlist` query IDs and comparisons |
| `orders.json` | Round IDs, each round's probe order and query order, and warm-up count |
| `selection.json` | `dataset_id`, `split_id`, `index_id`, calibration `stage_id`, `quality_floor`, selection rationale, increasing unique `candidate_nprobes`, per-value recall and exclusion reasons |

`dataset_id` is `sha256:` plus the hash of canonical JSON containing profile, source-role checksums, metric, normalization, and ID mapping. `split_id` similarly hashes dataset ID and both saved ID lists. Canonical JSON uses sorted keys, compact separators, and UTF-8. `index_id` is `sha256:` plus the index-file hash. Store full hashes.

`measurements.jsonl` has one row per measured search: `schema_version`, calibration `stage_id`, `index_id`, `split_id`, zero-based `round`, execution `position`, `query_id`, `nprobe`, returned `ids`, `result_count`, `recall_at_10`, and integer `search_ns`.

`summary.csv` has one row per `nprobe`: `query_count`, `round_count`, `timing_sample_count`, first-round `mean_recall_at_10`, pooled `median_search_ms`, and `p95_search_ms`. `round-summary.csv` has one row per round/value with query count, median, and p95. Save full precision; round only for display.

Write `stage.json` as running before work, and atomically replace it with complete only after closing and checking outputs. Failures exit nonzero and leave failed status when possible. A crash may leave running; downstream offline commands accept only complete inputs and verify their checksums. Write the service's index manifest last, after build checks pass.

## 5. Commands and configuration

Provide four explicit commands; data validation and splitting belong to `prepare`:

```text
python -m vdb.offline.main prepare   --config PATH
python -m vdb.offline.main build     --config PATH
python -m vdb.offline.main calibrate --config PATH
python -m vdb.offline.main select    --config PATH
```

Use YAML, reject unknown keys, resolve paths relative to the YAML file, and save all resolved defaults. Required fields depend on the command; there are no hidden paths or inferred quality targets. Read dataset/index metadata from completed input artifacts and reject conflicting configuration rather than overriding them.

| Configuration | Rule / first-version default |
|---|---|
| `dataset.profile` | Required: `sift1m`, `deep1m`, or `glove100`; fixes Section 2's search definition |
| `dataset.source_path` | Required: SIFT/Deep extracted directory, or GloVe HDF5 file; filenames/keys follow the inventory |
| `paths.prepared`, `paths.index`, `paths.calibration`, `paths.selection` | Explicit directories for the relevant input/output stages |
| `split.calibration_fraction`, `split.seed` | Defaults `0.2`, `20261025`; fraction strictly between 0 and 1 |
| `verification.sample_count`, `verification.seed` | Defaults `32`, `20261027`; positive count no larger than calibration size |
| `build.nlist`, `build.training_count`, `build.seed` | Defaults `1024`, `65536`, `20261026`; enough distinct training rows must exist |
| `build.iterations` | Default `20`; positive integer; set FAISS training `nredo=1` and disable verbose training |
| `build.block_rows` | Default `16384`; positive; also used for validation reads |
| `threads.faiss`, `threads.blas` | Required positive integers for build/calibrate; recorded and explicitly applied |
| `calibration.nprobes` | Default powers-of-two sweep described in Section 3.4; otherwise increasing unique integers in `[1,nlist]` |
| `calibration.rounds`, `calibration.warmup_queries`, `calibration.seed` | Defaults `3`, `128`, `20261028`; rounds ≥1, warm-up ≥0 |
| `calibration.purpose`, `calibration.machine_id` | Required: `development` or `official`, and a human-readable experiment-machine identifier |
| `selection.quality_floor`, `selection.rationale` | Required finite number in `[0,1]` and nonempty explanation |
| `selection.keep_nprobes`, `selection.exclusion_reasons` | Optional explicit subset of passing measured values; provide a reason for every omitted passing value |

Validate `training_count >= 39 * nlist` for this implementation, and reject impossible sampling rather than silently reducing the count. Changing build defaults creates a new index and requires new calibration. Record the actual training settings; do not rely on FAISS defaults.

Record CPU/platform, RAM when available, Python/NumPy/FAISS versions, native libraries/thread settings, and experiment-machine identifier. An unavailable hardware field is null. An `official` label alone does not establish comparable timing: the experiment owner must confirm the same physical machine, versions, thread settings, and comparable background load before using the results.

The selection is an input to service configuration, not a new service startup format. Copy its `candidate_nprobes` into `controller.candidate_nprobes` and use the corresponding saved index. Remaining controller settings come from service calibration. The runner reads the prepared queries, answer rows, and saved split; it does not need raw dataset loaders.

## 6. Implementation responsibilities

Use Python, NumPy, CPU FAISS, h5py, and YAML parsing. The local checks used Python 3.12.7, NumPy 2.5.4, h5py 3.16.0, and FAISS 1.15.1. Pin one tested environment for offline and online code; these verification versions are a working reference, not a requirement to upgrade another working environment.

| Module | Interfaces and responsibility |
|---|---|
| `offline/main.py`, `config.py` | Parse commands/YAML, validate command-specific fields, configure native thread environment before numerical imports, compose stages; no search logic |
| `offline/datasets.py` | `open_source(profile, path) -> DatasetSource`; expose shape metadata and raw `read_base(ids_or_slice)`, `read_training(ids)`, `read_queries(ids)`, `read_ground_truth(ids)`; preserve row IDs and ordering |
| `offline/prepare.py` | `prepare(config) -> PreparedDataset`; structural validation, source hashes, deterministic split, query/answer exports, sampled exact verification |
| `offline/artifacts.py` | Read/write manifests, identities, checksums, and stage status; `load_prepared(path)` verifies completed files and exposes raw query/answer arrays plus split IDs |
| `offline/build.py` | `build(config, prepared) -> IndexArtifact`; recheck source hashes, sample training rows, train/add/save a CPU IVF-Flat index with matching flat coarse quantizer, verify via shared core; owns no online policy |
| `offline/calibrate.py` | `calibrate(config, prepared, index) -> CalibrationArtifact`; persistent search thread, saved orders, warm-up, timed calls, raw records and summaries |
| `offline/select.py` | `select(config, calibration) -> Selection`; pure threshold/subset checks and selection output; no new searches or evaluation queries |
| `search_core/index.py` | Existing `load_index`, `prepare_query`, and `search` contract in [online service Section 8.1](online-search-service.md#81-search-core--search_coreindexpy); reused directly |
| `search_core/preprocessing.py` | `prepare_vectors(rows, normalization) -> contiguous float32 matrix`; copy before transforming, validate finite values, normalize only for `l2_unit`, reject zero norms; query preparation delegates here |
| `metrics.py` | Pure `recall_at_10(ids, truth_ids)` and nearest-rank percentile functions, reusable by the future runner; no dataset/service dependencies |

**Source readers.** For `.fvecs`/`.ivecs`, read little-endian 32-bit values, check file length and every row's dimension prefix, and return payloads as float32/int32. Use memory mapping or block reads. For HDF5, read the fixed keys from Section 2 in blocks. Query/training row selection must preserve requested order, including when the HDF5 reader requires internally sorting row IDs. Do not load all three base datasets together.

**Preprocessing and search.** Base/training preparation and `SearchCore.prepare_query` must use the same normalization implementation. Keep source/exported query arrays raw. Approximate calibration calls must use per-call IVF parameters with no mutation of shared `index.nprobe`; failure to support this API stops startup. Use the online contract for filtering `-1` results and rejecting invalid IDs/scores. Do not duplicate a different search path inside calibration.

**Exact verification.** Create a temporary flat L2/IP index over all prepared base rows, search verification queries, and release it before index building. Process one dataset at a time. For unequal returned IDs, recompute scores for the union of supplied/exact top-ten IDs using float64. Compare sorted squared-L2 scores, or sorted negative inner products, using `rtol=1e-5`, `atol=1e-6`; also require supplied scores to be ordered best-first within that tolerance. Pass only if the ten scores are equivalent, and record the tie note. This tolerance handles numerical differences; it does not change the ID-based Recall@10 definition.

**Reproducible sampling.** Use PCG64 with saved seeds and persist actual IDs/orders. Calibration uses one generator seeded with `calibration.seed`; in round order, first permute the probe list, then calibration query IDs. Never regenerate IDs from a different NumPy version when loading an existing artifact.

**Timing and writes.** Each timed call receives an already prepared `(1,dimension)` query. The timer starts immediately before `SearchCore.search` and stops on return, including its result validation. Buffer raw rows, write between probe blocks, and flush before stage completion. Do not include executor scheduling, vector preparation, recall calculation, or disk writes in `search_ns`. These isolated timings are still not a prediction of full service latency.

## 7. Development order and completion checks

Build the full SIFT path first: source reader → prepared dataset → saved index → shared-core search → calibration → selection. Then connect the fixed nprobe service and minimal runner. Extend the same offline interfaces to Deep and GloVe; do not create separate calibration implementations.

Before considering this subsystem implemented, verify:

- Small fixtures catch malformed dimensions, nonfinite vectors, invalid ground-truth IDs, zero norms, and query/answer row misalignment. Fixtures with a smaller base generate their own answers.
- The saved split is reproducible, disjoint, exhaustive, and never trains the index from query rows.
- GloVe preprocessing agrees between exact verification, index construction, and the service's query preparation; input arrays remain unchanged.
- Save/reload and `nprobe=nlist` checks pass on a small index, and per-call probe settings leave the index default unchanged.
- Raw record counts match `calibration_queries × tested_nprobes × rounds`; summaries regenerated from records match saved summaries.
- A selection rejects unmeasured/below-target values and incomplete calibration. A one-value selection is flagged.
- A real SIFT run completes all four commands; the unchanged service loader can load its index, and query/answer IDs remain aligned for the runner.

Full-dataset calibration results and numerical service-control choices are later experimental outputs. Completing the code does not establish that adaptive nprobe mode improves the final results.
