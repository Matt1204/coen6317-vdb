"""Run a versioned experiment scenario and archive its effective configuration."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Annotated, Literal

import httpx
from pydantic import AfterValidator, Field, PositiveFloat, PositiveInt
import yaml

from run_distributed_load import ROOT, fetch_status, parse_schedule, status_identity, utc_now, write_json
from vdb.proxy.config import Policy, ProxyConfig
from vdb.service.config import ServiceConfig, StrictModel


def validate_schedule(value):
    try:
        if parse_schedule(value):
            return value
    except argparse.ArgumentTypeError as error:
        raise ValueError(str(error)) from error
    raise ValueError("Provide at least one rate:seconds phase")


Schedule = Annotated[str, AfterValidator(validate_schedule)]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]*$")]


class RunnerConfig(StrictModel):
    schedule: Schedule
    warmup: Schedule | None = None
    processes: PositiveInt
    max_inflight_per_process: PositiveInt
    max_send_rps: PositiveInt | None = None
    request_timeout_s: PositiveFloat
    max_scheduler_lag_p95_ms: PositiveFloat
    max_scheduler_lag_p99_ms: PositiveFloat
    seed: int
    deadline_ms: PositiveFloat | None = None


class Arm(StrictModel):
    name: Slug
    node_cpus: list[PositiveFloat] = Field(min_length=1, max_length=3)
    node_config: str
    policy: Policy
    schedule: Schedule | None = None


class Scenario(StrictModel):
    schema_version: Literal[1] = 1
    name: Slug
    dataset: Literal["sift1m", "deep1m", "glove100"]
    compose_file: str
    proxy_config: str
    image: str
    faiss_threads: PositiveInt
    blocks: PositiveInt
    arm_order_seed: int
    reuse_nodes: bool = False
    drain_s: float = Field(default=0, ge=0)
    runner: RunnerConfig
    arms: list[Arm] = Field(min_length=1)


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def write_yaml(path, value):
    path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")


def archive_scenario(source, contents, scenario, run_dir):
    inputs = run_dir / "inputs"
    inputs.mkdir()
    (inputs / "source-scenario.yaml").write_text(contents, encoding="utf-8")
    effective = scenario.model_dump(exclude_none=True)
    for key, filename in (("compose_file", "compose.yaml"), ("proxy_config", "proxy.yaml")):
        shutil.copyfile(source.parent / effective[key], inputs / filename)
        effective[key] = f"inputs/{filename}"
    copied = {}
    for arm in effective["arms"]:
        node = (source.parent / arm["node_config"]).resolve()
        if node not in copied:
            name = f"node-{len(copied) + 1}-{node.name}"
            shutil.copyfile(node, inputs / name)
            copied[node] = f"inputs/{name}"
        arm["node_config"] = copied[node]
    write_yaml(run_dir / "scenario.yaml", effective)
    return Scenario.model_validate(effective)


def docker_output(args, **kwargs):
    return subprocess.check_output(["docker", *args], cwd=ROOT, text=True, **kwargs)


def prepare_compose(scenario, arm, run_dir, logs, setup, project, image_id, node_config):
    services = [f"node-{i}" for i in range(1, len(arm.node_cpus) + 1)]
    env = {
        "RUN_ID": logs.relative_to(ROOT / "runs").as_posix(),
        "DATASET": scenario.dataset,
        "MODE": "scenario",
        "POLICY": arm.policy,
        "NODE_CPUS": str(arm.node_cpus[0]),
        "FAISS_THREADS": str(scenario.faiss_threads),
    }
    env_file = setup / "compose.env"
    env_file.write_text("".join(f"{key}={value}\n" for key, value in env.items()), encoding="utf-8")
    common = ["compose", "--project-name", project, "--env-file", str(env_file)]
    base = docker_output([*common, "--project-directory", str(ROOT / "deploy"),
                          "-f", str(run_dir / scenario.compose_file), "config", "--format", "json"],
                         env=os.environ | env)
    rendered = json.loads(base)
    proxy_file = setup / "proxy.yaml"
    proxy = read_yaml(run_dir / scenario.proxy_config)
    proxy.update(
        policy=arm.policy,
        nodes=[node for node in proxy["nodes"] if node["id"] in services],
        output_root="/srv/vdb/runs",
    )
    proxy = ProxyConfig.model_validate(proxy)
    if {node.id for node in proxy.nodes} != set(services):
        raise ValueError("The proxy configuration must define an upstream for every selected node")
    write_yaml(proxy_file, proxy.model_dump())

    selected = {name: rendered["services"][name] for name in [*services, "proxy"]}
    for name, settings in selected.items():
        settings["image"] = image_id
        settings.pop("build", None)
        mounts = settings["volumes"]
        if name == "proxy":
            settings["ports"] = [{"target": proxy.port, "host_ip": "127.0.0.1"}]
            next(mount for mount in mounts if mount["target"] == "/srv/vdb/proxy.yaml")["source"] = str(proxy_file)
        else:
            settings.pop("ports", None)
            settings["cpus"] = arm.node_cpus[services.index(name)]
            mount = next(item for item in mounts if item["target"] == "/srv/vdb/configs")
            mount.update(source=str(node_config), target=f"/srv/vdb/configs/service-{scenario.dataset}-scenario.yaml")

    spec = setup / "compose.json"
    write_json(spec, {"services": selected, "networks": rendered["networks"]})
    return ["docker", *common, "-f", str(spec)], proxy.port


def ready_status(url, expected, policy):
    expires = time.monotonic() + 60
    while time.monotonic() < expires:
        try:
            status = fetch_status(url)
            if status["ready"] and status["up_nodes"] == expected:
                if status["policy"] != policy:
                    raise RuntimeError(f"Expected proxy policy {policy}, got {status['policy']}")
                return status
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for {expected} ready nodes at {url}")


def runner_args(scenario, arm, url, output, schedule):
    runner = scenario.runner
    args = [sys.executable, str(ROOT / "scripts/run_distributed_load.py"), str(output),
            "--scenario", f"{scenario.name}/{arm.name}", "--dataset", scenario.dataset,
            "--proxy-url", url, "--expected-nodes", str(len(arm.node_cpus)), "--schedule", schedule]
    for key, value in runner.model_dump(exclude={"schedule", "warmup"}, exclude_none=True).items():
        args.extend((f"--{key.replace('_', '-')}", str(value)))
    return args


def run_group(scenario, arms, run_dir, logs, project, image_id, results):
    logs.mkdir(parents=True)
    settings = logs / "setup"
    settings.mkdir()
    node_file = settings / "node.yaml"
    node = ServiceConfig.model_validate(read_yaml(run_dir / arms[0].node_config))
    node.output_root = "/srv/vdb/runs"
    node.faiss_threads = scenario.faiss_threads
    write_yaml(node_file, node.model_dump(exclude_none=True))
    compose = None
    node_ids = None
    try:
        for position, arm in enumerate(arms):
            print(f"{logs.relative_to(run_dir)}: {arm.name}", flush=True)
            setup = settings / arm.name
            setup.mkdir()
            command, internal_port = prepare_compose(
                scenario, arm, run_dir, logs, setup, project, image_id, node_file
            )
            compose = command
            start = ["up", "-d", "--no-build"]
            if position:
                time.sleep(scenario.drain_s)
                start.extend(("--force-recreate", "--no-deps", "proxy"))
            subprocess.run([*compose, *start], cwd=ROOT, check=True)
            host = subprocess.check_output([*compose, "port", "proxy", str(internal_port)],
                                           cwd=ROOT, text=True).strip()
            url = f"http://{host}"
            status = ready_status(url, len(arm.node_cpus), arm.policy)
            current_ids = status_identity(status)
            if node_ids is not None and current_ids != node_ids:
                raise RuntimeError("Node processes changed within a shared-node block")
            node_ids = current_ids

            suffix = f"-{arm.name}" if scenario.reuse_nodes else ""
            measurement = runner_args(scenario, arm, url, logs / f"runner{suffix}",
                                      arm.schedule or scenario.runner.schedule)
            commands = {"measurement": measurement}
            if scenario.runner.warmup:
                commands["warmup"] = runner_args(scenario, arm, url, logs / f"warmup{suffix}",
                                                scenario.runner.warmup)
            write_json(setup / "runner-argv.json", commands)
            outcome = {"arm": arm.name, "node_run_ids": current_ids,
                       "proxy_run_id": status["proxy_run_id"], "path": str(logs.relative_to(run_dir))}
            if "warmup" in commands:
                outcome["warmup_exit_code"] = subprocess.run(commands["warmup"], cwd=ROOT).returncode
            if outcome.get("warmup_exit_code", 0) == 0:
                outcome["measurement_exit_code"] = subprocess.run(measurement, cwd=ROOT).returncode
            write_json(setup / "result.json", outcome)
            results.append(outcome)
    finally:
        if compose is not None:
            subprocess.run([*compose, "down"], cwd=ROOT, check=True)


def execute(scenario, run_dir):
    record = {"started_at_utc": utc_now(), "status": "running", "results": []}
    index = run_dir / "execution.json"
    write_json(index, record)
    try:
        image_id = docker_output(["image", "inspect", "--format", "{{.Id}}", scenario.image]).strip()
        scenario.image = image_id
        write_yaml(run_dir / "scenario.yaml", scenario.model_dump(exclude_none=True))
        record["image_id"] = image_id
        rng = random.Random(scenario.arm_order_seed)
        blocks = []
        for _ in range(scenario.blocks):
            arms = list(scenario.arms)
            rng.shuffle(arms)
            blocks.append(arms)
        record["arm_order"] = [[arm.name for arm in arms] for arms in blocks]
        write_json(index, record)
        token = run_dir.name.rsplit("-", 1)[-1]
        for number, arms in enumerate(blocks, start=1):
            block = run_dir / f"block-{number:02d}"
            if scenario.reuse_nodes:
                run_group(scenario, arms, run_dir, block, f"vdb-{token}-{number}", image_id, record["results"])
            else:
                for position, arm in enumerate(arms, start=1):
                    run_group(scenario, [arm], run_dir, block / arm.name,
                              f"vdb-{token}-{number}-{position}", image_id, record["results"])
            write_json(index, record)
        valid = all(result.get("measurement_exit_code") == 0 for result in record["results"])
        record["status"] = "complete" if valid else "invalid"
        return 0 if valid else 1
    except BaseException as error:
        record.update(status="failed", error=str(error))
        raise
    finally:
        record["finished_at_utc"] = utc_now()
        write_json(index, record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="scenario YAML, including an archived scenario.yaml")
    parser.add_argument("--arm", action="append", help="run just the selected arm (repeatable)")
    parser.add_argument("--blocks", type=int, help="override the configured block count")
    args = parser.parse_args()
    source = args.config.resolve()
    try:
        contents = source.read_text(encoding="utf-8")
        scenario = Scenario.model_validate(yaml.safe_load(contents))
        names = {arm.name for arm in scenario.arms}
        if len(names) != len(scenario.arms):
            raise ValueError("Arm names must be unique")
        if args.arm:
            if unknown := set(args.arm) - names:
                raise ValueError(f"Unknown arm: {', '.join(sorted(unknown))}")
            scenario.arms = [arm for arm in scenario.arms if arm.name in args.arm]
        if args.blocks is not None:
            if args.blocks < 1:
                raise ValueError("--blocks must be positive")
            scenario.blocks = args.blocks
        node_settings = {((source.parent / arm.node_config).resolve(), tuple(arm.node_cpus))
                         for arm in scenario.arms}
        if scenario.reuse_nodes and len(node_settings) != 1:
            raise ValueError("Shared-node arms must use the same node configuration and CPU limits")
        for path in (source.parent / scenario.compose_file, source.parent / scenario.proxy_config,
                     *(node for node, _ in node_settings)):
            if not path.is_file():
                raise ValueError(f"Missing scenario input {path}")
        runs = ROOT / "runs"
        runs.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        run_dir = Path(tempfile.mkdtemp(prefix=f"{scenario.name}-{stamp}-", dir=runs))
        print(f"Run folder {run_dir}", flush=True)
        scenario = archive_scenario(source, contents, scenario, run_dir)
        return execute(scenario, run_dir)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, yaml.YAMLError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
