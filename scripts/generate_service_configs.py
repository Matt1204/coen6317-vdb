"""Generate fixed/latency/health development nodes bound to a measured selection.

Thresholds are transparent starting values, not final experimental targets.
Use measured service profiles to freeze settings before final comparisons.
"""

import argparse
from pathlib import Path
import os

import yaml

from vdb.offline.artifacts import read_json, verify_stage
from vdb.offline.config import load_config


def generate(config_path, output_dir):
    offline = load_config(config_path)
    selection_dir = Path(offline.paths.selection)
    verify_stage(selection_dir, "select")
    selection = read_json(selection_dir / "selection.json")
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    profile = offline.dataset.profile
    probes = selection["candidate_nprobes"]
    baseline = next(row for row in selection["measurements"] if row["nprobe"] == probes[0])
    # Leave headroom over isolated search timing, then validate with real traffic.
    budget = max(10.0, float(baseline["p95_search_ms"]) * 4)
    relative = lambda path: Path(os.path.relpath(Path(path).resolve(), output)).as_posix()
    base = dict(node_id=f"{profile}-node-1", index={
                    "path": relative(Path(offline.paths.index) / "index.faiss"),
                    "manifest_path": relative(Path(offline.paths.index) / "index-manifest.json")},
                http={"host": "127.0.0.1", "port": 8000}, initial_nprobe=probes[0], queue_capacity=32,
                faiss_threads=offline.threads.faiss, blas_threads=offline.threads.blas,
                output_root=relative(Path(__file__).resolve().parents[1] / "runs"),
                shutdown_grace_s=30.0, status_window_s=2.0,
                selection_path=relative(selection_dir / "selection.json"), health={"budget_ms": budget})
    paths = []
    for mode in ("fixed", "latency", "health"):
        values = dict(base, mode="fixed" if mode == "fixed" else "adaptive")
        if mode != "fixed":
            control = dict(algorithm=mode, candidate_nprobes=probes, window_s=2.0, interval_s=.5,
                           min_samples=20, cooldown_s=1.0)
            if mode == "latency":
                control.update(lower_ms=budget * .5, upper_ms=budget)
            else:
                control.update(lower_health=70.0, upper_health=90.0)
            values["controller"] = control
        path = output / f"service-{profile}-{mode}.yaml"
        with path.open("x", encoding="utf-8") as stream:
            stream.write("# Measured recall selection; development-only controller/budget parameters.\n")
            yaml.safe_dump(values, stream, sort_keys=False)
        paths.append(path)
    print("\n".join(map(str, paths)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output-dir", default="configs")
    args = parser.parse_args()
    generate(args.config, args.output_dir)
