"""Integration-only supervisor: newline on stdin asks the node to drain."""

import asyncio
import sys

from vdb.service.config import load_config
from vdb.service.main import create_server


async def run():
    server, runtime = create_server(load_config(sys.argv[1]))
    async def stop_on_input():
        await asyncio.to_thread(sys.stdin.readline)
        runtime.stop_accepting()
        server.should_exit = True
    stopper = asyncio.create_task(stop_on_input())
    await server.serve()
    await stopper
    if runtime.failure_reason:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(run())
