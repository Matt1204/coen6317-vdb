"""Verify downloaded benchmark checksums, extract known files, and audit shapes.

Audits do not certify supplied ground truth mathematically. Offline exact checks
remain necessary before building/calibrating each dataset's index.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import tarfile

import numpy as np

from vdb.offline.datasets import VecsReader


DATASETS = {
    "sift1m": dict(folder="sift1m", archive="sift.tar.gz", extracted="sift", prefix="sift",
                   sha256="92f1270c5e3a0cb46b89983e72b0511e4df065c31a9fa0276d8c9b1fca5bc81a",
                   dimension=128, base=1000000, training=100000, queries=10000),
    "deep1m": dict(folder="deep1m", archive="deep1M.tar.gz", extracted="deep1M", prefix="deep1M",
                   sha256="55d23b915ef9f18cdbd24f5859859b5588ed1d94f9d865a06d70e6497bee5f33",
                   dimension=256, base=1000000, training=300000, queries=1000),
    "glove100": dict(folder="glove-100", archive="glove-100-angular.hdf5",
                     sha256="544af1d5e84e112cd4749571dcfd8ca109818a572f850af75a3a09e093a953c4",
                     dimension=100, base=1183514, queries=10000),
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_rows(values, *, integer=False, base_count=None, zero_norm=False):
    for start in range(0, values.shape[0], 16384):
        block = np.asarray(values[start:start + 16384])
        if integer:
            if block.dtype.kind not in "iu" or (block < 0).any() or (block >= base_count).any():
                raise ValueError("Invalid ground-truth IDs")
            if np.any(np.diff(np.sort(block[:, :10], axis=1), axis=1) == 0):
                raise ValueError("Duplicate top-ten ground-truth IDs")
        else:
            if block.dtype.kind != "f" or not np.isfinite(block).all():
                raise ValueError("Nonfinite or non-floating vectors/scores")
            if zero_norm and np.any(np.sum(block.astype(np.float64) ** 2, axis=1) == 0):
                raise ValueError("Zero vector cannot be unit-normalized")


def verify(name, assets):
    spec = DATASETS[name]
    folder = Path(assets).resolve() / spec["folder"]
    archive = folder / spec["archive"]
    candidate = archive if archive.exists() else folder / (spec["archive"] + ".part")
    digest = sha(candidate)
    if digest != spec["sha256"]:
        raise ValueError(f"{name}: archive checksum mismatch")
    if candidate != archive:
        candidate.replace(archive)
    files = {}
    if name == "glove100":
        import h5py
        with h5py.File(archive, "r") as handle:
            distance = handle.attrs.get("distance")
            if isinstance(distance, bytes):
                distance = distance.decode()
            if distance != "angular":
                raise ValueError("Unexpected GloVe distance metadata")
            shapes = {"train": (spec["base"], 100), "test": (10000, 100),
                      "neighbors": (10000, 100), "distances": (10000, 100)}
            for key, expected in shapes.items():
                data = handle[key]
                if data.shape != expected:
                    raise ValueError(f"Unexpected shape for {key}")
                check_rows(data, integer=key == "neighbors", base_count=spec["base"], zero_norm=key in {"train", "test"})
                files[key] = {"shape": list(data.shape), "dtype": str(data.dtype)}
    else:
        sizes = {"base.fvecs": (spec["base"], spec["dimension"]),
                 "learn.fvecs": (spec["training"], spec["dimension"]),
                 "query.fvecs": (spec["queries"], spec["dimension"]),
                 "groundtruth.ivecs": (spec["queries"], 100)}
        expected_names = {f"{spec['extracted']}/{spec['prefix']}_{suffix}": shape for suffix, shape in sizes.items()}
        directory = folder / spec["extracted"]
        directory.mkdir(exist_ok=True)
        with tarfile.open(archive, "r:gz") as bundle:
            members = {}
            for member in bundle.getmembers():
                canonical = member.name.removeprefix("./")
                if canonical in expected_names:
                    if not member.isfile() or canonical in members:
                        raise ValueError("Invalid archive member")
                    members[canonical] = member
            if set(members) != set(expected_names):
                raise ValueError("Missing required vectors/ground truth in archive")
            for canonical, member in members.items():
                target = directory / Path(canonical).name
                with bundle.extractfile(member) as source:
                    if target.exists():
                        if hashlib.file_digest(source, "sha256").hexdigest() != sha(target):
                            raise ValueError("Existing extracted file differs from archive")
                    else:
                        with target.open("xb") as destination:
                            shutil.copyfileobj(source, destination, length=1024 * 1024)
                count, dimension = expected_names[canonical]
                reader = VecsReader(target, dimension=dimension, count=count, integer=target.suffix == ".ivecs")
                check_rows(reader.values, integer=target.suffix == ".ivecs", base_count=spec["base"])
                files[target.name] = {"shape": list(reader.shape), "sha256": sha(target), "bytes": target.stat().st_size}
    report = {"schema_version": 1, "dataset": name, "verified_at_utc": datetime.now(timezone.utc).isoformat(),
              "archive": archive.name, "archive_bytes": archive.stat().st_size, "archive_sha256": digest,
              "files": files, "structural_checks_passed": True, "exact_ground_truth_check": "not part of acquisition audit"}
    report_path = folder / "acquisition.json"
    report_path.write_text(json.dumps(report, indent=2, allow_nan=False), "utf-8")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=DATASETS, required=True)
    parser.add_argument("--assets", default="assets")
    args = parser.parse_args()
    verify(args.dataset, args.assets)
