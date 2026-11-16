"""Fresh stage directories, checksums, identities and verified input loading."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
from uuid import uuid4

import faiss
import numpy as np


def checksum(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identity(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def write_json(path, data):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False), "utf-8")
    temporary.replace(path)


def read_json(path):
    value = json.loads(Path(path).read_text("utf-8"), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    if type(value) is not dict or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        raise ValueError(f"Unsupported schema in {path}")
    return value


def environment():
    revision, dirty = None, None
    try:
        root = Path(__file__).resolve().parents[3]
        revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"],
                                           stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
        dirty = bool(subprocess.check_output(["git", "--no-optional-locks", "-C", str(root), "status", "--porcelain"],
                                            stderr=subprocess.DEVNULL, text=True, timeout=5).strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return {"python": platform.python_version(), "numpy": np.__version__, "faiss": faiss.__version__,
            "platform": platform.platform(), "cpu": platform.processor() or None, "ram_bytes": None,
            "faiss_threads": faiss.omp_get_max_threads(), "source_revision": revision, "source_dirty": dirty}


@contextmanager
def stage(directory, name, config, upstream=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    env = environment()
    metadata = {"schema_version": 1, "stage": name, "stage_id": str(uuid4()), "status": "running",
                "started_at_utc": datetime.now(timezone.utc).isoformat(), "ended_at_utc": None,
                "resolved_config": config.model_dump(), "upstream": upstream or {}, "environment": env,
                "source_revision": env["source_revision"], "source_dirty": env["source_dirty"],
                "output_checksums": {}, "failure_reason": None}
    write_json(directory / "stage.json", metadata)
    try:
        yield metadata
        metadata["output_checksums"] = {str(p.relative_to(directory)).replace("\\", "/"): checksum(p)
                                        for p in directory.rglob("*") if p.is_file() and p.name != "stage.json"}
        metadata["status"] = "complete"
    except BaseException as exc:
        metadata.update(status="failed", failure_reason=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        metadata["ended_at_utc"] = datetime.now(timezone.utc).isoformat()
        write_json(directory / "stage.json", metadata)


def verify_stage(directory, expected_stage):
    directory = Path(directory).resolve()
    metadata = read_json(directory / "stage.json")
    if metadata.get("status") != "complete" or metadata.get("stage") != expected_stage:
        raise ValueError("Input stage must be complete and of the expected type")
    checks = metadata.get("output_checksums")
    if not isinstance(checks, dict) or not checks:
        raise ValueError("Input stage has no output checksums")
    for name, expected in checks.items():
        path = (directory / name).resolve()
        if directory not in path.parents or not path.is_file() or checksum(path) != expected:
            raise ValueError(f"Invalid or changed artifact: {name}")
    return metadata


def load_prepared(path):
    path = Path(path)
    stage_meta = verify_stage(path, "prepare")
    required = {"dataset.json", "splits.json", "validation.json", "queries.npy", "ground-truth-top10.npy"}
    if not required <= stage_meta["output_checksums"].keys():
        raise ValueError("Prepared stage is missing required outputs")
    dataset = read_json(path / "dataset.json")
    if dataset["dataset_id"] != identity(dataset["identity"]):
        raise ValueError("Invalid dataset identity")
    splits = read_json(path / "splits.json")
    validation = read_json(path / "validation.json")
    queries = np.load(path / "queries.npy", allow_pickle=False, mmap_mode="r")
    truth = np.load(path / "ground-truth-top10.npy", allow_pickle=False, mmap_mode="r")
    if queries.dtype != np.float32 or queries.shape != (dataset["query_count"], dataset["dimension"]):
        raise ValueError("Invalid prepared query shape/dtype")
    if truth.dtype != np.int64 or truth.shape != (dataset["query_count"], 10):
        raise ValueError("Invalid prepared ground-truth shape/dtype")
    calibration, evaluation = splits["calibration_ids"], splits["evaluation_ids"]
    if (not calibration or not evaluation or any(type(i) is not int for i in calibration + evaluation)
            or calibration != sorted(set(calibration)) or evaluation != sorted(set(evaluation))
            or sorted(calibration + evaluation) != list(range(dataset["query_count"]))):
        raise ValueError("Invalid calibration/evaluation split")
    expected_split = identity({"dataset_id": dataset["dataset_id"], "calibration_ids": calibration, "evaluation_ids": evaluation})
    if (splits["dataset_id"] != dataset["dataset_id"] or splits["split_id"] != expected_split
            or not validation["passed"] or not set(validation["query_ids"]) <= set(calibration)):
        raise ValueError("Invalid split identity or verification scope")
    return {"stage": stage_meta, "dataset": dataset, "splits": splits, "validation": validation,
            "queries": queries, "truth": truth}


def source_records(source):
    hashes, records = {}, {}
    for role, reader in source.readers.items():
        if reader.path not in hashes:
            hashes[reader.path] = checksum(reader.path)
        records[role] = {"path": str(reader.path), "sha256": hashes[reader.path], "shape": list(reader.shape)}
        if hasattr(reader, "key"):
            records[role]["hdf5_key"] = reader.key
    return records
