"""Select only measured, recall-qualified settings from a completed calibration."""

import csv
import json
from pathlib import Path

from .artifacts import checksum, read_json, stage, verify_stage, write_json
from .calibrate import summarize


def select(config):
    if config.selection is None or not config.paths.calibration or not config.paths.selection:
        raise ValueError("selection settings, calibration and selection paths are required")
    directory = Path(config.paths.calibration)
    metadata = verify_stage(directory, "calibrate")
    details = read_json(directory / "calibration.json")
    with (directory / "measurements.jsonl").open(encoding="utf-8") as stream:
        summary, _ = summarize((json.loads(line) for line in stream), details["query_ids"], details["nprobes"], details["rounds"])
    with (directory / "summary.csv").open(encoding="utf-8", newline="") as stream:
        saved = list(csv.DictReader(stream))
    if len(saved) != len(summary) or any(float(a[key]) != float(b[key]) for a, b in zip(saved, summary) for key in b):
        raise ValueError("Saved summary does not match raw measurements")
    settings = config.selection
    passing = [r["nprobe"] for r in summary if r["mean_recall_at_10"] >= settings.quality_floor]
    kept = passing if settings.keep_nprobes is None else settings.keep_nprobes
    if not kept or kept != sorted(set(kept)) or not set(kept) <= set(passing):
        raise ValueError("No valid selection: candidates must be measured and meet the recall floor")
    for probe in set(passing) - set(kept):
        if not settings.exclusion_reasons.get(str(probe), "").strip():
            raise ValueError("Every omitted passing candidate needs an exclusion reason")
    output = Path(config.paths.selection)
    with stage(output, "select", config, {"calibration_stage_id": metadata["stage_id"],
               "calibration_stage_sha256": checksum(directory / "stage.json")}):
        write_json(output / "selection.json", {
            "schema_version": 1, "dataset_id": details["dataset_id"], "split_id": details["split_id"],
            "index_id": details["index_id"], "calibration_stage_id": metadata["stage_id"],
            "quality_floor": settings.quality_floor, "rationale": settings.rationale,
            "candidate_nprobes": kept, "adaptive_choice_available": len(kept) > 1,
            "measurements": summary, "exclusions": {str(r["nprobe"]):
                ("below_quality_floor" if r["nprobe"] not in passing else settings.exclusion_reasons[str(r["nprobe"])])
                for r in summary if r["nprobe"] not in kept},
        })
    return output
