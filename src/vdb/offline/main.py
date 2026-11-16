"""Prepare, build, calibrate and select for the three benchmark profiles."""

import argparse
import os

from .config import load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "build", "calibrate", "select"])
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    config = load_config(args.config)
    for variable in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[variable] = str(config.threads.blas)
    os.environ["OMP_NUM_THREADS"] = str(config.threads.faiss)
    import faiss
    faiss.omp_set_num_threads(config.threads.faiss)
    if args.command == "prepare":
        from .prepare import prepare
        result = prepare(config)
    elif args.command == "build":
        from .build import build
        result = build(config)
    elif args.command == "calibrate":
        from .calibrate import calibrate
        result = calibrate(config)
    else:
        from .select import select
        result = select(config)
    print(f"{args.command} complete: {result}", flush=True)


if __name__ == "__main__":
    main()
