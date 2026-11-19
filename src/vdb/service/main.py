"""Run one search node: python -m vdb.service.main --config PATH."""

import argparse
import os

from pydantic import ValidationError

from .config import ServiceConfig, load_config


def create_server(config):
    """Compose a node; also used by the real-process integration harness."""
    for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[name] = str(config.blas_threads)
    os.environ["OMP_NUM_THREADS"] = str(config.faiss_threads)
    # Numerical libraries are imported only after thread configuration.
    import uvicorn
    from vdb.search_core.index import load_index
    from .api import create_app
    from .execution import ServiceRuntime

    runtime = ServiceRuntime(config, load_index(config.index.path, config.index.manifest_path))

    class NodeServer(uvicorn.Server):
        def handle_exit(self, sig, frame):
            runtime.stop_accepting()
            super().handle_exit(sig, frame)

        async def shutdown(self, sockets=None):
            # Stop admission before Uvicorn waits for current handlers.
            runtime.stop_accepting()
            await super().shutdown(sockets)

    server = NodeServer(uvicorn.Config(create_app(runtime), host=config.http.host, port=config.http.port,
                                      workers=1, timeout_graceful_shutdown=config.shutdown_grace_s))
    runtime.on_fatal = lambda: setattr(server, "should_exit", True)
    return server, runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--node-id")
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--faiss-threads", type=int)
    args = parser.parse_args()
    # Resolve paths relative to the YAML file before applying command-line options.
    resolved = load_config(args.config).model_dump()
    for name in ("node_id", "faiss_threads"):
        value = getattr(args, name)
        if value is not None:
            resolved[name] = value
    for name in ("host", "port"):
        value = getattr(args, name)
        if value is not None:
            resolved["http"][name] = value
    try:
        config = ServiceConfig.model_validate(resolved)
    except ValidationError as error:
        parser.error(str(error))
    server, runtime = create_server(config)
    server.run()
    if runtime.failure_reason:
        # Python cannot stop a hung FAISS thread. Logs have already been closed
        # as incomplete by lifespan shutdown; terminate this CLI process only.
        os._exit(1)
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
