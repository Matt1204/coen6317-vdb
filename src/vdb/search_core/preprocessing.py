"""The one preprocessing path for index construction and queries."""

import numpy as np


def prepare_vectors(rows, normalization: str) -> np.ndarray:
    if normalization not in {"none", "l2_unit"}:
        raise ValueError("Unsupported normalization")
    # Do not let NumPy silently coerce JSON booleans/strings to numbers.
    if not isinstance(rows, np.ndarray):
        if not isinstance(rows, (list, tuple)) or any(
            not isinstance(row, (list, tuple))
            or any(type(value) not in (int, float) for value in row)
            for row in rows
        ):
            raise ValueError("Expected a matrix of numeric values")
    try:
        source = np.asarray(rows)
        if source.dtype.kind not in "iuf" or source.ndim != 2 or 0 in source.shape:
            raise ValueError("Expected a nonempty numeric matrix")
        with np.errstate(over="ignore", invalid="ignore"):
            result = np.array(source, dtype=np.float32, order="C", copy=True)
    except (TypeError, OverflowError) as exc:
        raise ValueError("Invalid numeric matrix") from exc
    if not np.isfinite(result).all():
        raise ValueError("Vectors must be finite and representable as float32")
    if normalization == "l2_unit":
        # Float64 accumulation avoids overflowing/underflowing float32 norms.
        norms = np.linalg.norm(result.astype(np.float64), axis=1)
        if (norms == 0).any():
            raise ValueError("Cannot normalize a zero vector")
        result[:] = result / norms[:, None]
    return result
