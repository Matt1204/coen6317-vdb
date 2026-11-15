import json

from fastapi.testclient import TestClient
import pytest

from vdb.service.api import create_app
from vdb.service.execution import ServiceRuntime


def test_search_health_status_and_persisted_records(config, core):
    runtime = ServiceRuntime(config, core)
    with TestClient(create_app(runtime)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/status").json()["recent"]["p95_service_ms"] is None
        response = client.post("/search", json={"request_id": "same", "vector": [1] * 8})
        assert response.status_code == 200
        data = response.json()
        assert len(data["ids"]) == 10 and data["nprobe"] == 8
        assert data["timing_ms"]["service"] == data["timing_ms"]["queue"] + data["timing_ms"]["search"]
        # Reused caller IDs are independent invocations, not deduplicated.
        assert client.post("/search", json={"request_id": "same", "vector": [1] * 8}).status_code == 200
        assert client.get("/status").json()["counters"]["completed"] == 2
        assert "path" not in client.get("/config").text
    manifest = json.loads((runtime.telemetry.directory / "manifest.json").read_text())
    assert manifest["status"] == "complete"
    assert manifest["observation_complete"]
    records = [json.loads(x) for x in (runtime.telemetry.directory / "requests.jsonl").read_text().splitlines()]
    assert len(records) == 2 and records[0]["observation_id"] != records[1]["observation_id"]
    assert not (runtime.telemetry.directory / "control.jsonl").read_text()


@pytest.mark.parametrize("body", [
    {}, {"request_id": "", "vector": [1] * 8}, {"request_id": 3, "vector": [1] * 8},
    {"request_id": "x", "vector": [1] * 7}, {"request_id": "x", "vector": [True] * 8},
    {"request_id": "x", "vector": ["1"] * 8},
    {"request_id": "x", "vector": [1] * 8, "nprobe": 1},
    {"request_id": "x", "vector": [1] * 8, "k": 10},
    {"request_id": "x", "vector": [[1] * 8]},
])
def test_invalid_body_is_not_admitted(config, core, body):
    runtime = ServiceRuntime(config, core)
    with TestClient(create_app(runtime)) as client:
        reply = client.post("/search", json=body)
        assert reply.status_code == 422
        assert reply.json()["error"]["code"] == "invalid_query"
        assert runtime.counters["admitted"] == 0 and runtime.counters["rejected"] == 1


def test_malformed_and_nonfinite_json(config, core):
    runtime = ServiceRuntime(config, core)
    with TestClient(create_app(runtime)) as client:
        for body in ("{", '{"request_id":"x","vector":[NaN,1,1,1,1,1,1,1]}'):
            assert client.post("/search", content=body, headers={"Content-Type": "application/json"}).status_code == 422
        assert client.post("/search", content="{}").status_code == 415
