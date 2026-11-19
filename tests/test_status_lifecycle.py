import asyncio
import json

import pytest

from vdb.service.config import ServiceConfig, TelemetryConfig, load_config
from vdb.service.execution import ServiceRuntime
from vdb.service.status import StatusWindow
from vdb.service.telemetry import Telemetry


def test_window_boundary_and_empty_state():
    window = StatusWindow(1)
    window.add(100, 2, 3, 100)
    assert window.snapshot(100)["p95_service_ms"] == 5
    assert window.snapshot(1_000_000_100)["sample_count"] == 0
    assert window.snapshot(1_000_000_100)["p95_service_ms"] is None


def test_config_rejects_unimplemented_and_unknown_options(config):
    original = config.model_dump()
    for patch in ({"mode": "adaptive"}, {"queue_capacity": True}, {"extra": 1},
                  {"status_window_s": float("nan")}, {"initial_nprobe": 0}):
        with pytest.raises(ValueError):
            ServiceConfig.model_validate(original | patch)


def test_config_paths_are_relative_to_yaml(artifact_factory, tmp_path):
    path, manifest, _ = artifact_factory()
    import yaml
    config_file = tmp_path / "node.yaml"
    config_file.write_text(yaml.safe_dump(dict(node_id="node", mode="fixed", initial_nprobe=8,
        queue_capacity=2, faiss_threads=1, blas_threads=1, output_root="runs",
        index={"path": str(path.relative_to(tmp_path)), "manifest_path": str(manifest.relative_to(tmp_path))})))
    loaded = load_config(config_file)
    assert loaded.index.path == str(path)
    assert loaded.output_root == str(tmp_path / "runs")


def test_bounded_telemetry_fails_without_blocking(tmp_path):
    failures = []
    writer = Telemetry(tmp_path, "test", TelemetryConfig(buffer_records=1, batch_records=1), failures.append)
    assert writer.emit("requests", {"n": 1})
    assert not writer.emit("requests", {"n": 2})
    assert writer.failed.is_set() and failures == ["telemetry_buffer_full"]


async def test_log_failure_stops_admission_and_marks_incomplete(config, core):
    runtime = ServiceRuntime(config, core)
    await runtime.start()
    runtime.telemetry.fail("injected_write_failure")
    await asyncio.sleep(0)
    reply = runtime.try_submit(runtime.new_context(), core.prepare_query([1] * 8))
    assert reply.status == 503
    assert reply.body["error"]["code"] == "observation_failed"
    await runtime.stop()
    manifest = json.loads((runtime.telemetry.directory / "manifest.json").read_text())
    assert manifest["status"] == "failed" and not manifest["observation_complete"]


async def test_graceful_drain_keeps_accepted_work(config, core):
    runtime = ServiceRuntime(config, core)
    await runtime.start()
    tasks = [runtime.try_submit(runtime.new_context(), core.prepare_query([v] * 8)) for v in (1, 2)]
    await runtime.stop()
    assert all(task.result_future.result().status == 200 for task in tasks)
    assert runtime.counters["completed"] == 2
    assert not runtime.ready
