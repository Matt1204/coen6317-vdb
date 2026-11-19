"""Run one search proxy against a fixed replica pool."""

import argparse
from pathlib import Path
from typing import get_args

import uvicorn
import yaml

from vdb.search_core.manifest import IndexIdentity
from .api import ProxyRuntime, create_app
from .config import Policy, ProxyConfig, load_config


def create_server(config: ProxyConfig, expected: IndexIdentity) -> tuple[uvicorn.Server, ProxyRuntime]:
    runtime = ProxyRuntime(config, expected)
    # Use one worker so all requests share node state and slot counts.
    server = uvicorn.Server(uvicorn.Config(
        create_app(runtime), host=config.host, port=config.port, workers=1, timeout_graceful_shutdown=10
    ))
    runtime.on_fatal = lambda: setattr(server, "should_exit", True)
    return server, runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--index-manifest", required=True, type=Path)
    parser.add_argument("--policy", choices=get_args(Policy))
    args = parser.parse_args()
    try:
        config = load_config(args.config, args.policy)
        expected = IndexIdentity.model_validate_json(args.index_manifest.read_bytes())
    except (OSError, ValueError, yaml.YAMLError) as error:
        parser.error(str(error))
    server, runtime = create_server(config, expected)
    server.run()
    if runtime.failure_reason is not None or not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
