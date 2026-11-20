# Stage 1 calibration memo

November 20, 2026

## Setup

Ran on Zihan's Mac in Docker using `coen6317-vdb:calibration-79bddbb` (Linux ARM64, FAISS 1.16.0). Each run used 1 CPU, 1 FAISS thread, and 1 BLAS thread. We searched the saved IVF-Flat indexes with 1,024 clusters each. SIFT1M and Deep1M use L2. GloVe-100 uses inner product on unit-normalized vectors.

We swept powers of two from `nprobe=1` through `1024` in three randomized rounds, with 128 warm-up searches per probe per round. SIFT1M and GloVe-100 each used 2,000 calibration queries and held out 8,000. Deep1M used 200 and held out 800. The three sweeps recorded 138,600 measured searches.

## Results

Recall is the mean share of the ten ground-truth neighbors returned per calibration query. The p50 and p95 figures time the prepared-query search call. HTTP and queueing are measured in the load pilot.

### SIFT1M

| `nprobe` | Mean Recall@10 | p50 / p95 (ms) |
|---:|---:|---:|
| 1 | 40.98% | 0.043 / 0.061 |
| 2 | 57.28% | 0.059 / 0.090 |
| 4 | 72.52% | 0.091 / 0.143 |
| 8 | 84.42% | 0.157 / 0.242 |
| **16** | **93.03%** | 0.282 / 0.404 |
| 32 | 97.79% | 0.537 / 0.710 |
| 64 | 99.53% | 1.057 / 1.373 |
| 128 | 99.89% | 2.012 / 2.774 |
| 256 | 99.94% | 3.781 / 4.143 |
| 512 | 99.94% | 7.338 / 9.406 |
| 1024 | 99.94% | 14.836 / 16.714 |

### Deep1M

| `nprobe` | Mean Recall@10 | p50 / p95 (ms)  |
| -------: | -------------: | --------------: |
| 1        | 38.70%         | 0.095 / 0.138   |
| 2        | 54.60%         | 0.134 / 0.196   |
| 4        | 68.95%         | 0.224 / 0.322   |
| 8        | 81.55%         | 0.379 / 0.570   |
| **16**   | **91.10%**     | 0.676 / 1.000   |
| 32       | 96.35%         | 1.261 / 1.775   |
| 64       | 98.95%         | 2.412 / 3.160   |
| 128      | 99.80%         | 4.565 / 5.525   |
| 256      | 99.90%         | 8.930 / 10.116  |
| 512      | 100.00%        | 17.480 / 18.727 |
| 1024     | 100.00%        | 37.033 / 38.631 |

### GloVe-100

| `nprobe` | Mean Recall@10 | p50 / p95 (ms)  |
| -------: | -------------: | --------------: |
| 1        | 38.45%         | 0.040 / 0.057   |
| 2        | 51.47%         | 0.057 / 0.083   |
| 4        | 63.02%         | 0.089 / 0.138   |
| 8        | 72.90%         | 0.150 / 0.245   |
| 16       | 81.25%         | 0.272 / 0.401   |
| 32       | 87.48%         | 0.485 / 0.649   |
| **64**   | **92.45**%     | 0.902 / 1.147   |
| 128      | 96.30%         | 1.770 / 2.179   |
| 256      | 98.67%         | 3.432 / 4.265   |
| 512      | 99.76%         | 6.673 / 8.877   |
| 1024     | 100.00%        | 12.172 / 15.243 |

## Final Stage 1 `nprobe` ranges

We kept each measured value at or above 90% mean Recall@10. The controller moves between entries in the list and starts at the first value.

| Index | Calibrated candidates | Probes for the first load pilot |
|---|---|---|
| SIFT1M | `[16, 32, 64, 128, 256, 512, 1024]` | `16, 32, 64` |
| Deep1M | `[16, 32, 64, 128, 256, 512, 1024]` | `16, 32, 64` |
| GloVe-100 | `[64, 128, 256, 512, 1024]` | `64, 128, 256` |

Each fixed Docker node matched the search core on all 32 verification queries at its starting probe.

For each index, the highest pilot probe costs about 3–4× as much as the lowest at p95 and gains 6–8 percentage points of recall. Sweep request rates with each probe held fixed to find where queueing starts, then set the controller's upper limit and the burst rate.

Local run artifacts are under the gitignored `runs/` directory. [SIFT1M](../../runs/sift1m-docker-20261120-9DNvZo/) · [Deep1M](../../runs/deep-glove-docker-20261120-AmEX3P/deep1m/) · [GloVe-100](../../runs/deep-glove-docker-20261120-AmEX3P/glove100/)
