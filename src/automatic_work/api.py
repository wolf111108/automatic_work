"""Thin HTTP adapter. Bind to loopback; one Uvicorn worker owns the business ledger."""

import os
import secrets
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header
from fastapi.responses import JSONResponse

from .config import from_env
from .engine import Engine, RunInput
from .errors import WorkflowError
from .stages import STAGES


def create_app(data_dir: Path | None = None, api_token: str | None = None) -> FastAPI:
    engine = Engine(data_dir or Path(os.environ.get("AW_DATA_DIR", "var")), config=from_env())
    token = api_token if api_token is not None else os.environ.get("AW_API_TOKEN", "")
    app = FastAPI(title="automatic_work", version="0.3.1")
    app.state.engine = engine

    def authenticate(authorization: Annotated[str | None, Header()] = None):
        if not token or not secrets.compare_digest(authorization or "", f"Bearer {token}"):
            raise WorkflowError("E_AUTH", "A configured API bearer token is required")

    auth = [Depends(authenticate)]

    @app.exception_handler(WorkflowError)
    async def handle_error(request, exc):
        status = 401 if exc.code == "E_AUTH" else 404 if exc.code == "E_NOT_FOUND" else 409
        return JSONResponse(
            status_code=status, content={"error": {"code": exc.code, "message": str(exc)}}
        )

    @app.get("/healthz")
    def health():
        with engine.ledger.connect() as db:
            db.execute("SELECT 1").fetchone()
        return {
            "status": "ok",
            "environment": engine.config.environment,
            "external_side_effects": engine.config.is_draft,
        }

    @app.get("/stages", dependencies=auth)
    def stages():
        return [asdict(s) for s in STAGES.values()]

    @app.post("/runs", dependencies=auth)
    def create_run(body: RunInput):
        return engine.ledger.snapshot(engine.create_run(body))

    @app.get("/runs/{run_id}", dependencies=auth)
    def get_run(run_id: str):
        return engine.ledger.snapshot(run_id)

    @app.post("/runs/{run_id}/advance", dependencies=auth)
    def advance(run_id: str):
        return engine.advance(run_id)

    @app.post("/tasks/{task_id}/execute", dependencies=auth)
    def execute(task_id: str):
        return engine.execute(task_id)

    @app.post("/stages/{stage_id}/tasks/{task_id}/execute", dependencies=auth)
    def execute_stage(stage_id: str, task_id: str):
        if engine.ledger.task(task_id)["stage_id"] != stage_id:
            raise WorkflowError("E_STAGE_MISMATCH", "Task belongs to a different stage")
        return engine.execute(task_id)

    @app.post("/runs/{run_id}/stop", dependencies=auth)
    def stop(run_id: str):
        engine.ledger.stop(run_id)
        return engine.ledger.snapshot(run_id)

    @app.post("/runs/{run_id}/archive", dependencies=auth)
    def archive(run_id: str):
        return {"task_id": engine.request_archive(run_id)}

    @app.get("/recovery/expired-leases", dependencies=auth)
    def expired():
        return {"next_action": "reconcile", "tasks": engine.ledger.expired_leases()}

    @app.get("/reconcile", dependencies=auth)
    def reconcile():
        return engine.ledger.reconcile_report()

    @app.get("/provider-calls", dependencies=auth)
    def provider_calls(run_id: str | None = None):
        return engine.ledger.provider_calls(run_id)

    @app.get("/events", dependencies=auth)
    def events():
        return engine.ledger.pending_events()

    @app.post("/events/{event_id}/ack", dependencies=auth)
    def acknowledge(event_id: str):
        engine.ledger.acknowledge(event_id)
        return {"acknowledged": event_id}

    return app
