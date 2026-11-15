# Local dataset artifacts

Downloaded on 2026-10-25 for the three confirmed families: SIFT1M, GloVe-100, and Deep1M. The files live under `assets/` and are gitignored. Counts and dimensions below were read from the downloaded files.

## Current checkout verification: 2026-11-15

All three datasets were downloaded again into this feature checkout and verified
against the archive checksums below. Every required vector/answer file passed
shape, row-header, finite-value and ground-truth ID checks; GloVe also passed
angular-metadata and nonzero-norm checks. Deep1M was confirmed as 256-dimensional.
Local acquisition reports are `assets/sift1m/acquisition.json`,
`assets/glove-100/acquisition.json`, and `assets/deep1m/acquisition.json`.

All three datasets have completed offline preparation, sampled exact-ground-truth
verification, index build, full calibration and recall-qualified selection. See
[dataset setup](dataset-setup.md) and the current
[handoff validation](validation/search-node-handoff.md). The earlier
[SIFT1M validation](validation/sift1m-service-check.md) remains historical evidence.

## SIFT1M

- Source: <ftp://ftp.irisa.fr/local/texmex/corpus/sift.tar.gz>
- Course listing: <http://corpus-texmex.irisa.fr/>
- Archive: `assets/sift1m/sift.tar.gz` (168,280,445 bytes)
- SHA-256: `92f1270c5e3a0cb46b89983e72b0511e4df065c31a9fa0276d8c9b1fca5bc81a`
- Metric for this benchmark: Euclidean (L2)

| File | Shape |
| --- | --- |
| `assets/sift1m/sift/sift_base.fvecs` | 1,000,000 × 128 float32 |
| `assets/sift1m/sift/sift_learn.fvecs` | 100,000 × 128 float32 |
| `assets/sift1m/sift/sift_query.fvecs` | 10,000 × 128 float32 |
| `assets/sift1m/sift/sift_groundtruth.ivecs` | 10,000 × 100 int32 |

## GloVe-100

- Downloaded file: <http://ann-benchmarks.com/glove-100-angular.hdf5>
- This is the ANN-Benchmarks packaging of Stanford GloVe Twitter 27B at 100 dimensions. The course-listed Stanford page is <https://nlp.stanford.edu/projects/glove/>. The raw zip at `nlp.stanford.edu` refused the connection on this download, so the prepared benchmark file was used instead.
- This is not the CUHK `glove1.2m` file. That collection entry is 200-dimensional.
- Archive: `assets/glove-100/glove-100-angular.hdf5` (485,413,888 bytes)
- SHA-256: `544af1d5e84e112cd4749571dcfd8ca109818a572f850af75a3a09e093a953c4`
- Metric recorded in the file: `angular`

| HDF5 dataset | Shape |
| --- | --- |
| `train` | 1,183,514 × 100 float32 |
| `test` | 10,000 × 100 float32 |
| `neighbors` | 10,000 × 100 int32 |
| `distances` | 10,000 × 100 float32 |

## Deep1M

- Source: <https://www.cse.cuhk.edu.hk/systems/hash/gqr/dataset/deep1M.tar.gz>
- Course listing: <https://www.cse.cuhk.edu.hk/systems/hash/gqr/datasets.html>
- Archive: `assets/deep1m/deep1M.tar.gz` (1,237,118,624 bytes)
- SHA-256: `55d23b915ef9f18cdbd24f5859859b5588ed1d94f9d865a06d70e6497bee5f33`
- Measured dimension: **256**. This is the CUHK deep1M artifact, not the 96-dimensional first million vectors of Yandex Deep1B.
- The archive does not record a distance metric.

| File | Shape |
| --- | --- |
| `assets/deep1m/deep1M/deep1M_base.fvecs` | 1,000,000 × 256 float32 |
| `assets/deep1m/deep1M/deep1M_learn.fvecs` | 300,000 × 256 float32 |
| `assets/deep1m/deep1M/deep1M_query.fvecs` | 1,000 × 256 float32 |
| `assets/deep1m/deep1M/deep1M_groundtruth.ivecs` | 1,000 × 100 int32 |

The same directory also contains `deep1M_groundtruth.lshbox` and `deep1M_groundtruth.ivecs.lshbox`. Their headers say `1000` queries and `20` neighbors, so they are a separate top-20 ground-truth file, not a copy of the `.ivecs` file.
