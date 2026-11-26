"""Create the folder for one Docker run and save its name as RUN_ID."""

from datetime import datetime
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vdb.local_time import MONTREAL, montreal_stamp

ENV_PATH = ROOT / "deploy" / ".env"
POLICIES = ("round_robin", "p2c_inflight", "health_p2c", "health_p2c_tolerant")


def read_env(text):
    values = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def replace_run_id(text, run_id):
    line = f"RUN_ID={run_id}"
    updated, count = re.subn(r"^RUN_ID=.*$", line, text, count=1, flags=re.M)
    if count:
        return updated
    if text and not text.endswith("\n"):
        text += "\n"
    return text + line + "\n"


def run_folder_name(dataset, mode, policy, when):
    policy_slug = policy.replace("_", "-")
    return f"{montreal_stamp(when)}_{dataset}-{mode}-{policy_slug}"


def unused_name(parent, name):
    candidate = name
    number = 2
    while (parent / candidate).exists():
        candidate = f"{name}-{number}"
        number += 1
    return candidate


def main():
    try:
        text = ENV_PATH.read_text(encoding="utf-8")
    except OSError:
        raise SystemExit("Copy deploy/.env.example to deploy/.env and set DATASET, MODE, and POLICY first.\n")

    env = read_env(text)
    dataset = env.get("DATASET", "")
    mode = env.get("MODE", "")
    policy = env.get("POLICY", "")
    config = ROOT / "configs" / f"service-{dataset}-{mode}.yaml"
    if not config.is_file():
        raise SystemExit(
            f"No settings file configs/service-{dataset}-{mode}.yaml. "
            "Check DATASET and MODE in deploy/.env.\n"
        )
    if policy not in POLICIES:
        choices = ", ".join(POLICIES)
        raise SystemExit(f"POLICY in deploy/.env must be one of: {choices}.\n")

    when = datetime.now(MONTREAL)
    name = unused_name(ROOT / "runs", run_folder_name(dataset, mode, policy, when))
    (ROOT / "runs" / name).mkdir(parents=True)
    ENV_PATH.write_text(replace_run_id(text, name), encoding="utf-8")
    print(f"Run folder: runs/{name}")


if __name__ == "__main__":
    main()
