"""HTTP adapter; all FAISS calls execute outside the event loop."""

import asyncio
from contextlib import asynccontextmanager
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from .models import Reply
from .status import current_status


def create_app(runtime):
    @asynccontextmanager
    async def lifespan(app):
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="COEN 6317 Search Node", version="0.1.0", lifespan=lifespan)
    app.state.runtime = runtime

    @app.get("/health")
    async def health():
        return JSONResponse({"ready": runtime.ready, "node_id": runtime.config.node_id,
                             "service_run_id": runtime.run_id, "index_id": runtime.core.manifest.index_id,
                             "mode": runtime.config.mode, "current_nprobe": runtime.current_nprobe,
                             "reason": runtime.reason}, status_code=200 if runtime.ready else 503)

    @app.get("/config")
    async def config():
        return {"schema_version": 1, "node_id": runtime.config.node_id,
                "service_run_id": runtime.run_id, "index": runtime.core.manifest.model_dump(),
                "mode": runtime.config.mode, "k": 10, "current_nprobe": runtime.current_nprobe,
                "queue_capacity": runtime.config.queue_capacity,
                "candidate_nprobes": runtime.config.controller.candidate_nprobes if runtime.config.controller else [runtime.current_nprobe],
                "quality_floor": runtime.selection["quality_floor"] if runtime.selection else None,
                "controller": runtime.config.controller.model_dump() if runtime.config.controller else None,
                "health": runtime.config.health.model_dump() if runtime.config.health else None,
                "faiss_threads": runtime.config.faiss_threads, "blas_threads": runtime.config.blas_threads}

    @app.get("/status")
    async def status():
        return current_status(runtime)

    async def disconnected(request):
        while True:
            if (await request.receive())["type"] == "http.disconnect":
                return

    @app.post("/search")
    async def search(request: Request):
        context = runtime.new_context()
        task, watcher = None, None
        try:
            if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                reply = runtime.reject(context, "unsupported_media_type", 415)
            else:
                try:
                    body = await request.json()
                    if isinstance(body, dict) and type(body.get("request_id")) is str and 1 <= len(body["request_id"]) <= 128:
                        context.request_id = body["request_id"]
                    if not isinstance(body, dict) or set(body) != {"request_id", "vector"} or context.request_id is None:
                        raise ValueError("Invalid fields")
                    if type(body["vector"]) is not list:
                        raise ValueError("Expected numeric array")
                    query = runtime.core.prepare_query(body["vector"])
                except (ValueError, TypeError, OverflowError, UnicodeDecodeError, json.JSONDecodeError):
                    reply = runtime.reject(context, "invalid_query", 422)
                else:
                    submitted = runtime.try_submit(context, query)
                    if isinstance(submitted, Reply):
                        reply = submitted
                    else:
                        task = submitted
                        watcher = asyncio.create_task(disconnected(request))
                        done, _ = await asyncio.wait((task.result_future, watcher), return_when=asyncio.FIRST_COMPLETED)
                        if watcher in done:
                            runtime.cancel_client(task)
                            return JSONResponse({}, status_code=499)
                        reply = task.result_future.result()
            headers = {"X-Node-Run-Id": runtime.run_id}
            sample = runtime.health_sample
            if sample is not None:
                headers["X-Node-Health"] = f"{sample['health_score']:.2f}"
                headers["X-Node-Health-Seq"] = str(sample["sequence"])
            return JSONResponse(reply.body, status_code=reply.status, headers=headers)
        except (ClientDisconnect, asyncio.CancelledError):
            if task:
                runtime.cancel_client(task)
            elif not context.finalized:
                context.client_cancelled = True
                context.cancellation_reason = "disconnect"
                runtime.counters["client_cancellations_observed"] += 1
                runtime.reject(context, "client_disconnected", None)
            raise
        finally:
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    return app
