"""Plot scheduled response delivery and probe changes from experiment logs."""

import argparse
from collections import Counter, defaultdict
from itertools import accumulate, cycle
import json
from math import ceil
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import NullLocator, PercentFormatter


def read_jsonl(path):
    with path.open(encoding="utf-8") as stream:
        yield from map(json.loads, stream)


def load_run(folder):
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    if summary["invalid_reasons"]:
        raise ValueError(f"{folder}: invalid run ({', '.join(summary['invalid_reasons'])})")
    schedule = summary["schedule"]
    if summary["arrival_mode"] != "scheduled":
        raise ValueError(f"{folder}: a scheduled run is required")
    phases = defaultdict(list)
    for row in read_jsonl(folder / "sent-requests.jsonl"):
        phases[row["phase"]].append(row)
    if any(len(phases[phase["name"]]) != phase["count"] for phase in schedule):
        raise ValueError(f"{folder}: request counts differ from the schedule")
    return summary, phases


def completion_plot(ax, phase, runs):
    curves = []
    for label, _, phases in runs:
        rows = phases[phase["name"]]
        successes = [row for row in rows if row["outcome"] == "success"]
        latency = sorted(row["completion_lateness_ms"] for row in successes)
        curves.append((label, latency, len(rows)))
        recall = (
            f"{sum(row['recall_at_10'] for row in successes) / len(successes):.5f}"
            if successes else "n/a"
        )
        failures = Counter(
            row.get("error_code") or row["outcome"] for row in rows if row["outcome"] != "success"
        )
        print(f"{phase['name']}  {label}  success {len(successes)}/{len(rows)}"
              f"  Recall@10 {recall}  failures {dict(failures)}")
    end = max((latency[-1] for _, latency, _ in curves if latency), default=1) * 1.04
    for label, latency, planned in curves:
        delivery = [count / planned for count in range(len(latency) + 1)]
        ax.step([0, *latency, end], [*delivery, delivery[-1]],
                where="post", linewidth=1.8, label=label)
    ax.set(xlim=(0, end), ylim=(0, 1.04), xlabel="Time from planned arrival (ms)",
           title=f"{phase['rate']:g} requests/s")
    ax.yaxis.set_major_formatter(PercentFormatter(xmax=1))
    ax.grid(alpha=0.25)


def node_probe_steps(folder, replies, end):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    config = manifest["resolved_config"]
    initial = config["initial_nprobe"]
    decisions = list(read_jsonl(folder / "control.jsonl"))
    if manifest["status"] != "complete" or not decisions:
        raise ValueError(f"{folder}: complete controller logs are required")
    probe_by_version = {1: initial}
    probe_by_version.update((row["policy_version"], row["new_nprobe"]) for row in decisions)

    anchors = {}
    for row in read_jsonl(folder / "requests.jsonl"):
        request_id = row["request_id"]
        if request_id in replies:
            reply = replies[request_id]
            if (reply["service_run_id"] != row["service_run_id"]
                    or reply["nprobe"] != row["nprobe_used"]
                    or row["nprobe_used"] != probe_by_version.get(row["policy_version_used"])):
                raise ValueError(f"{folder}: inconsistent nprobe for {request_id}")
            anchors[request_id] = (reply["sent_s"], row["received_ns"] / 1e9)
    if not anchors or anchors.keys() != replies.keys():
        raise ValueError(f"{folder}: missing search-node matches for successful replies")
    # Estimate the relative clock origin from the shortest send-to-node path
    # among matched requests near the start of measurement.
    first_send = min(sent for sent, _ in anchors.values())
    offset = min(received - sent for sent, received in anchors.values() if sent < first_send + 2)

    steps = [(0, initial)]
    for decision in sorted(decisions, key=lambda row: row["decision_ns"]):
        elapsed = decision["decision_ns"] / 1e9 - offset
        if elapsed >= end:
            break
        probe = decision["new_nprobe"]
        if elapsed <= 0:
            steps[0] = (0, probe)
        elif probe != steps[-1][1]:
            steps.append((elapsed, probe))
    steps.append((end, steps[-1][1]))
    return steps, config["controller"]["candidate_nprobes"]


def probe_steps_figure(label, schedule, phases, runner_folder):
    boundaries = [0, *accumulate(phase["seconds"] for phase in schedule)]
    end = boundaries[-1]
    rates = [phase["rate"] for phase in schedule]
    bins = [0] * ceil(end)
    replies = defaultdict(dict)
    for phase in schedule:
        for row in phases[phase["name"]]:
            if row["sent_s"] is not None and 0 <= row["sent_s"] < end:
                bins[int(row["sent_s"])] += 1
            if row["outcome"] == "success":
                replies[row["node_id"]][row["request_id"]] = row

    config = json.loads((runner_folder / "config.json").read_text(encoding="utf-8"))
    node_dirs = {}
    for manifest_path in sorted(runner_folder.parent.glob("node-*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        node = manifest["node_id"]
        if manifest["service_run_id"] == config["node_run_ids"].get(node):
            node_dirs[node] = manifest_path.parent
    if node_dirs.keys() != config["node_run_ids"].keys():
        raise ValueError(f"{runner_folder}: missing node logs for this runner")

    fig, (traffic, probes) = plt.subplots(2, 1, sharex=True, figsize=(10, 5.6),
                                        layout="constrained")
    edges = [*range(len(bins)), end]
    bins[-1] /= edges[-1] - edges[-2]
    traffic.stairs(bins, edges, color="#789bbb", linewidth=1.5, label="Actual sends")
    traffic.step(boundaries, [*rates, rates[-1]], where="post", color="#17365b",
                 linewidth=2.0, linestyle="--", label="Scheduled")
    for start, stop, rate in zip(boundaries, boundaries[1:], rates):
        traffic.annotate(f"{rate:g}", ((start + stop) / 2, rate), xytext=(0, 7),
                         textcoords="offset points", ha="center", color="#17365b")
    traffic.set_ylabel("Cluster requests/s")
    traffic.legend(loc="upper left", ncols=2, frameon=False)
    traffic.set_ylim(0, max(*rates, *bins) * 1.22)

    styles = cycle([("#18785c", "-", 4), ("#6d4a9c", "--", 2.7), ("#bd511c", ":", 2)])
    candidates = set()
    for (node, folder), (color, style, width) in zip(node_dirs.items(), styles):
        steps, ladder = node_probe_steps(folder, replies[node], end)
        seconds, values = zip(*steps)
        probes.step(seconds, values, where="post", label=node,
                    color=color, linestyle=style, linewidth=width)
        candidates.update(ladder)
    probes.set(yscale="log", ylabel="nprobe", xlabel="Elapsed measurement time (s)",
               xlim=(0, end), ylim=(min(candidates) / 1.3, max(candidates) * 1.55))
    probes.set_yticks(sorted(candidates), labels=[str(probe) for probe in sorted(candidates)])
    probes.yaxis.set_minor_locator(NullLocator())
    probes.legend(loc="upper right", ncols=3, frameon=False)
    for axis in (traffic, probes):
        axis.grid(axis="y", alpha=0.25)
        for boundary in boundaries[1:-1]:
            axis.axvline(boundary, color="0.75", linewidth=0.9, zorder=0)
    fig.suptitle(label, x=0.065, ha="left", fontweight="bold")
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("completion", "probe-steps"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--run", action="append", nargs=2, required=True,
                        metavar=("LABEL", "RUNNER_DIR"))
    parser.add_argument("--phase", type=int, help="one-indexed phase for the completion plot")
    args = parser.parse_args()
    if args.kind == "probe-steps" and len(args.run) != 1:
        parser.error("probe-steps requires one adaptive arm")
    try:
        runs = [(label, *load_run(Path(folder))) for label, folder in args.run]
    except (OSError, ValueError) as error:
        parser.error(str(error))
    reference = runs[0][1]
    schedule = reference["schedule"]
    for label, summary, _ in runs[1:]:
        if any(summary[key] != reference[key] for key in ("schedule", "index_id", "split_id")):
            parser.error(f"{label} uses a different index, query split, or schedule")
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    if args.kind == "completion":
        if args.phase is None or not 1 <= args.phase <= len(schedule):
            parser.error(f"specify --phase between 1 and {len(schedule)}")
        fig, ax = plt.subplots(figsize=(7, 3.7), layout="constrained")
        completion_plot(ax, schedule[args.phase - 1], runs)
        ax.set_ylabel("Successful share of planned requests")
        ax.legend(loc="lower right")
    else:
        label, _, phases = runs[0]
        try:
            fig = probe_steps_figure(label, schedule, phases, Path(args.run[0][1]))
        except (OSError, ValueError) as error:
            parser.error(str(error))
    fig.savefig(args.output, dpi=180)


if __name__ == "__main__":
    main()
