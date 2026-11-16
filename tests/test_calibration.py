import json
from pathlib import Path

import pytest

from test_offline import offline_config  # shared tiny, generated-truth fixture
from vdb.offline.artifacts import read_json, load_prepared
from vdb.offline.build import build
from vdb.offline.calibrate import calibrate, summarize
from vdb.offline.config import CalibrationConfig, SelectionConfig
from vdb.offline.prepare import prepare
from vdb.offline.select import select


def test_calibration_and_selection_roundtrip(offline_config, tmp_path):
    config = offline_config
    config.paths.calibration = str(tmp_path / "calibration")
    config.paths.selection = str(tmp_path / "selection")
    config.calibration = CalibrationConfig(rounds=2, warmup_queries=2, purpose="development", machine_id="test")
    config.selection = SelectionConfig(quality_floor=.90, rationale="fixture")
    prepare(config)
    build(config)
    directory = calibrate(config)
    details = read_json(directory / "calibration.json")
    assert details["nprobes"] == [1, 2, 4]
    rows = [json.loads(line) for line in (directory / "measurements.jsonl").read_text().splitlines()]
    assert len(rows) == 4 * 3 * 2
    prepared = load_prepared(config.paths.prepared)
    assert set(row["query_id"] for row in rows) == set(prepared["splits"]["calibration_ids"])
    assert not set(row["query_id"] for row in rows) & set(prepared["splits"]["evaluation_ids"])
    summaries, _ = summarize(rows, details["query_ids"], details["nprobes"], 2)
    assert summaries[-1]["mean_recall_at_10"] == 1
    selection = read_json(select(config) / "selection.json")
    assert 4 in selection["candidate_nprobes"]
    assert all(r["mean_recall_at_10"] >= .9 for r in selection["measurements"] if r["nprobe"] in selection["candidate_nprobes"])
    for bad in (rows[:-1], rows + [rows[0]]):
        with pytest.raises(ValueError):
            summarize(bad, details["query_ids"], details["nprobes"], 2)
    changed = [dict(row) for row in rows]
    changed[-1]["ids"] = list(reversed(changed[-1]["ids"]))
    with pytest.raises(ValueError, match="changed"):
        summarize(changed, details["query_ids"], details["nprobes"], 2)
    config.paths.selection = str(tmp_path / "bad-selection")
    config.selection.keep_nprobes = [8]
    with pytest.raises(ValueError, match="measured"):
        select(config)
    assert not Path(config.paths.selection).exists()


def test_calibration_requires_explicit_context(offline_config):
    with pytest.raises(ValueError, match="required"):
        calibrate(offline_config)
    for candidates in ([], [2, 1], [1, 1], [0], [True]):
        with pytest.raises(ValueError):
            CalibrationConfig(purpose="development", machine_id="test", nprobes=candidates)
