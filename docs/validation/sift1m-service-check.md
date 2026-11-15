# SIFT1M development integration check

Recorded 2026-11-15. This check validates the data/index/service path. It is not
a final benchmark, an nprobe calibration sweep, or an SLO result.

## Inputs and build

- Source: documented TEXMEX SIFT1M archive, SHA-256
  `92f1270c5e3a0cb46b89983e72b0511e4df065c31a9fa0276d8c9b1fca5bc81a`.
- Full base: 1,000,000 vectors, 128 dimensions, L2 without normalization.
- All base/learning/query rows passed finite-value and dimension checks; supplied
  ground truth passed range and top-ten uniqueness checks.
- Saved split: 2,000 calibration / 8,000 evaluation queries; disjoint and exhaustive.
- All 32 sampled calibration-query answer lists passed full-base exact verification.
- IVF-Flat: nlist=1024, 65,536 distinct rows from the separate 100,000-row learning
  source, seed=20261026, 20 iterations, nredo=1; added all base rows in order.
- All 32 save/reload checks and nprobe=nlist distance-equivalence checks passed.

Index ID:
`sha256:0112983b336c3da673f0da72ae20e1da3ebd6ea30f8e28b3c80312e10a12d532`

Split ID:
`sha256:f2907c6eb3b664fb2c3e916914f116109407b3dc5a4585026b37996a7783434d`

## HTTP result

- One temporary real HTTP node loaded the full index at fixed nprobe=8.
- All 32 calibration-verification queries returned the same IDs and equivalent
  scores as the shared offline core, with the expected applied nprobe and run ID.
- Mean Recall@10 on this small subset: **0.85625**. This does not establish recall
  on all calibration queries or evaluation queries and does not qualify nprobe=8
  against any chosen quality floor.
- All 32 terminal request records persisted; run manifest status was `complete`.
- Service run: `9fdb9b33-e2bd-4c5b-8956-34da420a5853`.
- No client latency target, load capacity or controller parameter was selected.

## Reproducibility

Commands and artifact paths are in README and `docs/dataset-setup.md`. Raw evidence:
`assets/derived/sift1m/prepared/`, `assets/derived/sift1m/index/`,
`assets/derived/sift1m/http-check.json`, and the named run under `runs/`.
These generated artifacts remain ignored by Git; this small report is shareable.

Environment: Windows 11, Python 3.12.2, NumPy 2.5.4, FAISS 1.16.0;
four FAISS threads and one configured BLAS thread. The stages recorded base
revision `f79b3be24898850c6dac124ceecd93f0b6cd2191` with uncommitted implementation
changes. No timing values are presented as controlled experimental measurements.

Regression validation after the offline additions: **54 tests passed**, including
malformed vector files, changed/incomplete artifacts, reproducible splits,
save/reload, unchanged source files and the existing two-node HTTP tests.
`pip check` reported no dependency conflicts. One upstream Starlette TestClient
deprecation warning remains; it did not affect these results.
