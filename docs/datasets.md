# Prepare the benchmark datasets

Use the [Python environment from the README](../README.md#build-and-installation)
and run the commands from the repository root. The downloads, extracted files,
and generated indexes live under `assets/`. Allow about 7 GB for the three
datasets and their offline artifacts, plus space for temporary downloads and
experiment logs. The synthetic demo in the README uses its own small index.

## Download and verify

Run the block for each dataset you want to use. If you already have the
archive at the named path, start with the verifier. It checks the archive hash
and file structure and extracts the required SIFT1M or Deep1M files. The
`.part` downloads are renamed once their checksums match.

### SIFT1M

```bash
mkdir -p assets/sift1m
curl --fail --location --output assets/sift1m/sift.tar.gz.part \
  ftp://ftp.irisa.fr/local/texmex/corpus/sift.tar.gz
.venv/bin/python scripts/verify_dataset_downloads.py --dataset sift1m
```

### Deep1M

```bash
.venv/bin/python scripts/download_deep1m.py --output assets/deep1m
.venv/bin/python scripts/verify_dataset_downloads.py --dataset deep1m
```

The [downloader](../scripts/download_deep1m.py) uses resumable HTTP ranges
and checks the assembled archive. The benchmark uses the 256-dimensional
CUHK Deep1M dataset. Use that archive with the supplied config.

### GloVe-100

```bash
mkdir -p assets/glove-100
curl --fail --location --output assets/glove-100/glove-100-angular.hdf5.part \
  https://ann-benchmarks.com/glove-100-angular.hdf5
.venv/bin/python scripts/verify_dataset_downloads.py --dataset glove100
```

### Dataset inventory

| Dataset and source | Input after verification | Base vectors × dimensions | Queries | Search metric |
|---|---|---:|---:|---|
| [SIFT1M](http://corpus-texmex.irisa.fr/) | `assets/sift1m/sift/` | 1,000,000 × 128 | 10,000 | L2 |
| [CUHK Deep1M](https://www.cse.cuhk.edu.hk/systems/hash/gqr/dataset/deep1M.tar.gz) | `assets/deep1m/deep1M/` | 1,000,000 × 256 | 1,000 | L2 |
| [ANN-Benchmarks GloVe-100](https://ann-benchmarks.com/glove-100-angular.hdf5) | `assets/glove-100/glove-100-angular.hdf5` | 1,183,514 × 100 | 10,000 | Inner product after unit normalization |

| Archive | SHA-256 |
|---|---|
| `sift.tar.gz` | `92f1270c5e3a0cb46b89983e72b0511e4df065c31a9fa0276d8c9b1fca5bc81a` |
| `deep1M.tar.gz` | `55d23b915ef9f18cdbd24f5859859b5588ed1d94f9d865a06d70e6497bee5f33` |
| `glove-100-angular.hdf5` | `544af1d5e84e112cd4749571dcfd8ca109818a572f850af75a3a09e093a953c4` |

Each verifier writes an `acquisition.json` next to the source data. The IVF
training set comes from the SIFT1M or Deep1M learning vectors, or sampled
GloVe-100 base rows. GloVe-100 comes from the Twitter 27B vectors packaged by
ANN-Benchmarks with angular ground truth.

## Build the index

Set `dataset` to `sift1m`, `deep1m`, or `glove100`, then use the matching
[offline config](../configs/). Run each stage after the preceding one completes.

```bash
dataset=sift1m
offline_config="configs/offline-${dataset}.yaml"
.venv/bin/python -m vdb.offline.main prepare --config "$offline_config"
.venv/bin/python -m vdb.offline.main build --config "$offline_config"
```

`prepare` validates the vectors and checks a sample against exact search.
It saves the 20% calibration split and 80% evaluation split. `build` trains
and saves the IVF-Flat index with 1,024 lists. These stages write to
`assets/derived/<dataset>/prepared/` and `assets/derived/<dataset>/index/`.

## Calibrate and select probes

Choose one calibration path for a fresh index. For a local deployment, continue
with the same config.

```bash
.venv/bin/python -m vdb.offline.main calibrate --config "$offline_config"
.venv/bin/python -m vdb.offline.main select --config "$offline_config"
```

For the report experiments, use the [single-thread Docker calibration](experiments.md#calibrate-on-one-cpu)
after `build`. Both paths sweep powers of two through 1,024 over three
randomized rounds and select probes with mean calibration Recall@10 of at
least 0.90. The runner measures recall separately on the held-out queries.

The stock service configs load the index and
`assets/derived/<dataset>/selection/recall90-v2/selection.json`. Keep the
`stage.json` files alongside the artifacts. Stages require a fresh output
directory when rerun, so reuse complete artifacts or use a fresh checkout for
another full build with the stock configs. For custom output paths, generate
matching service configs with
[`scripts/generate_service_configs.py`](../scripts/generate_service_configs.py).
The [offline reference](design/offline-preparation-and-calibration.md)
describes artifact formats and checks.
