# Dataset acquisition and calibrated search nodes

Exactly three benchmark families are required: SIFT1M, GloVe-100, and CUHK Deep1M.
Archive hashes and shapes are recorded in [the inventory](datasets.md). The
`assets/` tree is ignored by Git; do not commit raw data, indexes, or run logs.
Allow roughly 7 GB for archives, extracted data, three indexes, calibration logs
and service checks. Deep1M downloads temporarily need another 1.24 GB for chunks.

## Download and verify

Run from the repository root, using the Python environment from README. The lock
includes h5py for inspecting the GloVe HDF5 file. Existing verified files can be
reused; do not redownload into a completed file. Download to `.part` filenames,
then the verifier publishes the final filename only after a checksum match.

```powershell
New-Item -ItemType Directory -Force assets/sift1m, assets/glove-100, assets/deep1m
curl.exe --fail --location --output assets/sift1m/sift.tar.gz.part ftp://ftp.irisa.fr/local/texmex/corpus/sift.tar.gz
.venv/Scripts/python scripts/verify_dataset_downloads.py --dataset sift1m

curl.exe --fail --location --output assets/glove-100/glove-100-angular.hdf5.part https://ann-benchmarks.com/glove-100-angular.hdf5
.venv/Scripts/python scripts/verify_dataset_downloads.py --dataset glove100

.venv/Scripts/python scripts/download_deep1m.py --output assets/deep1m
.venv/Scripts/python scripts/verify_dataset_downloads.py --dataset deep1m
```

SIFT uses the documented FTP source because its alternative HTTPS hostname had a
certificate mismatch during acquisition; verification uses the pre-recorded SHA-256.
Deep1M uses resumable 16 MiB ranges with four connections because a full GET stalled.
The assembled archive must match the documented checksum before publication.

The verifier extracts only the four required vector/ground-truth files from each
archive. Existing extracted files must match archive contents; none are silently
overwritten. Auxiliary Deep LSHBOX answer files remain in the retained archive.
It checks every row prefix, expected counts/dimensions, finite values, in-range
neighbor IDs, distinct top-ten IDs, and GloVe's angular metadata/nonzero norms.
Each dataset receives a local `acquisition.json` report. These structural checks
are not a mathematical verification of every ground-truth answer.

Expected final paths:

| Dataset | Source data path |
|---|---|
| SIFT1M | `assets/sift1m/sift/` |
| GloVe-100 | `assets/glove-100/glove-100-angular.hdf5` |
| Deep1M | `assets/deep1m/deep1M/` |

CUHK Deep1M is 256-dimensional. Do not substitute the 96-dimensional Deep1B subset
without changing metadata and regenerating all dependent artifacts.

## Prepare and build SIFT1M

The included `configs/offline-sift1m.yaml` uses source-relative paths and writes
fresh artifacts under `assets/derived/sift1m/`. It preserves source files.

```powershell
.venv/Scripts/python -m vdb.offline.main prepare --config configs/offline-sift1m.yaml
.venv/Scripts/python -m vdb.offline.main build --config configs/offline-sift1m.yaml
```

Outputs include raw queries, supplied top-ten answers, fixed calibration/evaluation
IDs, sampled exact verification, source checksums, a trained IVF-Flat index,
training row IDs, service manifest and build checks. Each stage records running/
complete/failed state. Downstream stages reject incomplete or changed inputs.
The build uses the separate SIFT learning vectors, never calibration/evaluation
queries. A completed service manifest is published only after validation succeeds.

The raw source path is part of provenance; to relocate raw sources, rerun preparation
into a new output directory with an updated config. For a rebuilt index, use a new
index output directory and later recalibrate. Existing artifacts are not overwritten.

## Search and check

After calibration and selection below, launch `configs/service-sift1m-health.yaml` as documented in README. Alternatively run the
automated `scripts/check_sift1m_service.py` command there with the service stopped.
The HTTP check reuses the 32 exact-verification calibration queries, not the 8,000
held-out evaluation queries. It saves a development-only report and checks terminal
request logs and a complete shutdown manifest.

## Calibration and all three datasets

Use the same four stages with `offline-sift1m.yaml`, `offline-deep1m.yaml`, or
`offline-glove100.yaml`. GloVe uses normalized inner product and trains from base
rows; SIFT and Deep use L2 and their separate learning files. Raw exported queries
remain unnormalized. The held-out query sets remain untouched by calibration.

```powershell
.venv/Scripts/python -m vdb.offline.main calibrate --config configs/offline-sift1m.yaml
.venv/Scripts/python -m vdb.offline.main select --config configs/offline-sift1m.yaml
```

The default sweep measures powers of two through nlist, all calibration queries,
three randomized rounds and 128 warm-up queries per probe/round. A complete run
contains every expected record; results must repeat across rounds. The configured
0.90 mean calibration recall floor was explicitly approved by the user. Candidate
selection rejects unmeasured/below-floor settings and requires reasons for omitted
passing values. A single passing candidate is valid but provides no adaptive choice.

Use measured `service-<profile>-fixed.yaml`, `-latency.yaml`, or `-health.yaml` for
integration. The old provisional SIFT nprobe=8 config is historical only. Generate
fresh node configs after a changed index/calibration; startup rejects stale or
mismatched selection artifacts. See the handoff guide for current measured results.
