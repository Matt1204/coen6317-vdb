"""Pure metrics; no service or dataset dependencies."""

import math


def nearest_rank(values, percentile=0.95):
    if not 0 < percentile <= 1:
        raise ValueError("Percentile must be in (0, 1]")
    ordered = sorted(values)
    if any(not math.isfinite(x) for x in ordered):
        raise ValueError("Metric samples must be finite")
    return ordered[math.ceil(percentile * len(ordered)) - 1] if ordered else None


def recall_at_10(ids, truth_ids):
    truth = list(truth_ids)[:10]
    if len(truth) != 10 or len(set(truth)) != 10:
        raise ValueError("Expected ten distinct ground-truth IDs")
    return len(set(list(ids)[:10]) & set(truth)) / 10
