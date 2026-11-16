import asyncio
import json

import pytest

from vdb.offline.artifacts import checksum, write_json
from vdb.service.config import ControllerConfig, HealthConfig, ServiceConfig
from vdb.service.control import evaluate, validate_selection
from vdb.service.execution import ServiceRuntime
from vdb.service.health import health_score
from vdb.service.status import snapshot


def controller(**changes):
    return ControllerConfig.model_validate(dict(algorithm="latency", candidate_nprobes=[1, 2, 4, 8],
        window_s=1., interval_s=.02, min_samples=2, cooldown_s=1., lower_ms=10., upper_ms=20.) | changes)


def state(p95=15, count=2, score=70):
    return {"recent": {"sample_count": count, "outcome_count": count, "p95_service_ms": p95}, "health_score": score}


def test_latency_boundaries_and_cooldown():
    cfg = controller()
    assert evaluate(cfg, state(21), 4, None, 0)["new_nprobe"] == 2
    assert evaluate(cfg, state(9), 4, None, 0)["new_nprobe"] == 8
    for p95 in (10, 20):
        assert evaluate(cfg, state(p95), 4, None, 0)["reason"] == "deadband"
    assert evaluate(cfg, state(21, 1), 4, None, 0)["reason"] == "insufficient_samples"
    assert evaluate(cfg, state(21), 4, 0, 999999999)["reason"] == "cooldown"
    assert evaluate(cfg, state(21), 4, 0, 1000000000)["reason"] == "down"
    assert evaluate(cfg, state(21), 1, None, 0)["overload_at_floor"]
    assert evaluate(cfg, state(9), 8, None, 0)["reason"] == "at_ceiling"


def test_health_decisions_and_raw_inputs():
    cfg = controller(algorithm="health", lower_ms=None, upper_ms=None, lower_health=40., upper_health=80.)
    assert evaluate(cfg, state(score=39), 4, None, 0)["new_nprobe"] == 2
    assert evaluate(cfg, state(score=81), 4, None, 0)["new_nprobe"] == 8
    assert evaluate(cfg, state(score=40), 4, None, 0)["reason"] == "deadband"
    errors = state(score=99)
    errors["recent"]["failure_count"] = 1
    assert evaluate(cfg, errors, 4, None, 0)["reason"] == "errors_present"
    raw = dict(ready=True, queue_depth=10, queue_capacity=10, oldest_waiting_ms=100., active_dispatch_elapsed_ms=0.,
               recent=dict(p95_service_ms=100., outcome_count=10, late_success_count=5, failure_count=5))
    health = health_score(raw, HealthConfig(budget_ms=100.))
    assert health["components"] == dict(queue=1., latency=1., age=1., miss=.5, error=.5)
    assert health["score"] == pytest.approx(12.5)
    raw["ready"] = False
    assert health_score(raw, HealthConfig(budget_ms=100.))["score"] == 0
    with pytest.raises(ValueError):
        HealthConfig(budget_ms=100., queue_weight=.9)


def selection_file(tmp_path, core):
    directory = tmp_path / "selection"
    directory.mkdir()
    path = directory / "selection.json"
    write_json(path, {"schema_version": 1, "index_id": core.manifest.index_id,
                      "dataset_id": core.manifest.dataset_id, "split_id": "fixture",
                      "quality_floor": .9, "candidate_nprobes": [2, 4, 8],
                      "measurements": [{"nprobe": p, "mean_recall_at_10": .95} for p in (2, 4, 8)]})
    write_json(directory / "stage.json", {"schema_version": 1, "stage": "select", "status": "complete",
                                          "output_checksums": {path.name: checksum(path)}})
    return str(path)


def test_selection_rejects_changed_or_incompatible_artifacts(config, core, tmp_path):
    from pathlib import Path
    path = Path(selection_file(tmp_path, core))
    config.selection_path = str(path)
    original = json.loads(path.read_text())
    validate_selection(config, core.manifest)
    for changed in (original | {"index_id": "another-index"},
                    original | {"quality_floor": .99},
                    original | {"candidate_nprobes": [2, 4, 8, core.manifest.nlist + 1]}):
        write_json(path, changed)
        with pytest.raises(ValueError, match="changed artifact"):
            validate_selection(config, core.manifest)
        # Even a newly checksummed selection must satisfy the semantic contract.
        stage_path = path.parent / "stage.json"
        stage = json.loads(stage_path.read_text())
        stage["output_checksums"][path.name] = checksum(path)
        write_json(stage_path, stage)
        with pytest.raises(ValueError):
            validate_selection(config, core.manifest)


async def test_periodic_controller_and_selection_binding(config, core, tmp_path):
    path = selection_file(tmp_path, core)
    settings = config.model_dump() | {"mode": "adaptive", "selection_path": path,
        "controller": controller(candidate_nprobes=[2, 4, 8], cooldown_s=0.).model_dump()}
    runtime = ServiceRuntime(ServiceConfig.model_validate(settings), core)
    await runtime.start()
    try:
        # Seed recent observations; no reliance on machine performance thresholds.
        now = runtime.now_ns()
        runtime.window.add(now, 30, 1, now)
        runtime.window.add(now, 30, 1, now)
        for _ in range(50):
            if runtime.current_nprobe == 2:
                break
            await asyncio.sleep(.01)
        assert runtime.current_nprobe == 2 and runtime.policy_version >= 3
        assert snapshot(runtime)["policy_version"] == runtime.policy_version
    finally:
        await runtime.stop()
    rows = [json.loads(line) for line in (runtime.telemetry.directory / "control.jsonl").read_text().splitlines()]
    assert [r["new_nprobe"] for r in rows[:2]] == [4, 2]
    settings["initial_nprobe"] = 1
    with pytest.raises(ValueError):
        ServiceConfig.model_validate(settings)
    settings["initial_nprobe"] = 8
    settings["controller"]["candidate_nprobes"] = [1, 2, 4, 8]
    with pytest.raises(ValueError, match="outside"):
        ServiceRuntime(ServiceConfig.model_validate(settings), core)


async def test_health_counts_failures_but_not_invalid_input(config, core):
    config.health = HealthConfig(budget_ms=1.)
    runtime = ServiceRuntime(config, core)
    await runtime.start()
    try:
        runtime.reject(runtime.new_context(), "invalid_query", 422)
        assert snapshot(runtime)["recent"]["outcome_count"] == 0
        runtime.reject(runtime.new_context(), "queue_full", 503)
        status = snapshot(runtime)
        assert status["recent"]["failure_count"] == 1
        assert status["health_components"]["error"] == 1
    finally:
        await runtime.stop()


async def test_live_controller_does_not_change_dispatched_query(config, core, tmp_path):
    from test_execution import GateCore
    selection = selection_file(tmp_path, core)
    settings = config.model_dump() | {"mode": "adaptive", "selection_path": selection,
        "controller": controller(candidate_nprobes=[2, 4, 8], cooldown_s=0.).model_dump()}
    gate = GateCore(core)
    runtime = ServiceRuntime(ServiceConfig.model_validate(settings), gate)
    await runtime.start()
    try:
        first = runtime.try_submit(runtime.new_context(), core.prepare_query([1] * 8))
        assert await asyncio.to_thread(gate.entered.wait, 2)
        second = runtime.try_submit(runtime.new_context(), core.prepare_query([2] * 8))
        now = runtime.now_ns()
        runtime.window.add(now, 30, 1, now)
        runtime.window.add(now, 30, 1, now)
        for _ in range(50):
            if runtime.current_nprobe == 2:
                break
            await asyncio.sleep(.01)
        assert runtime.current_nprobe == 2
        gate.release.set()
        assert (await first.result_future).body["nprobe"] == 8
        assert (await second.result_future).body["nprobe"] == 2
        assert first.context.policy_version_used < second.context.policy_version_used
    finally:
        gate.release.set()
        await runtime.stop()
