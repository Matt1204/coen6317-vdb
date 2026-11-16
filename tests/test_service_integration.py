from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import yaml


def test_two_real_node_processes(artifact_factory, config, tmp_path):
    path, manifest, base = artifact_factory()
    processes, urls = [], []
    # Allocate distinct ports together, then release just before launch.
    reservations = [socket.socket() for _ in range(2)]
    for sock in reservations:
        sock.bind(("127.0.0.1", 0))
    ports = [sock.getsockname()[1] for sock in reservations]
    for sock in reservations:
        sock.close()
    try:
        for i, port in enumerate(ports):
            settings = config.model_dump()
            settings.update(node_id=f"node-{i}", http={"host": "127.0.0.1", "port": port},
                            index={"path": str(path), "manifest_path": str(manifest)})
            settings["queue_capacity"] = 32
            filename = tmp_path / f"node-{i}.yaml"
            filename.write_text(yaml.safe_dump(settings), "utf-8")
            processes.append(subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("live_node.py")), str(filename)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0))
            urls.append(f"http://127.0.0.1:{port}")
        with httpx.Client(timeout=3, trust_env=False) as client:
            for process, url in zip(processes, urls):
                deadline = time.monotonic() + 20
                while True:
                    if process.poll() is not None:
                        raise AssertionError(process.stdout.read())
                    try:
                        if client.get(url + "/health").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    if time.monotonic() > deadline:
                        raise AssertionError("Search node did not become ready")
                    time.sleep(0.05)
            health = [client.get(url + "/health").json() for url in urls]
            assert health[0]["service_run_id"] != health[1]["service_run_id"]
            assert health[0]["index_id"] == health[1]["index_id"]
            def send(pair):
                node, query_id = pair
                return client.post(urls[node] + "/search", json={
                    "request_id": f"node-{node}-query-{query_id}", "vector": base[query_id].tolist()})
            with ThreadPoolExecutor(max_workers=8) as executor:
                responses = list(executor.map(send, [(n, q) for n in range(2) for q in range(10)]))
            assert all(response.status_code == 200 for response in responses)
            for response in responses:
                data = response.json()
                assert data["ids"][0] == int(data["request_id"].split("-")[-1])
            statuses = [client.get(url + "/status").json() for url in urls]
            assert all(s["counters"]["completed"] == 10 for s in statuses)
    finally:
        for process in processes:
            try:
                output, _ = process.communicate(input="stop\n", timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                output, _ = process.communicate()
                raise AssertionError("Node failed to drain: " + output)
            assert process.returncode == 0, output
    manifests = [json.loads(p.read_text()) for p in Path(config.output_root).glob("*/manifest.json")]
    assert len(manifests) == 2
    assert all(m["status"] == "complete" and m["counters"]["completed"] == 10 for m in manifests)
