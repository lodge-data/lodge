"""Unified governed HTTP surface for approved Lodge platform models."""

from __future__ import annotations

import json
import os
import threading
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from lodge_model_serving.managed_runtime import ManagedModelRuntime


class PredictionRequest(BaseModel):
    request_id: uuid.UUID
    deployment_id: uuid.UUID
    rows: list[dict[str, Any]] = Field(min_length=1)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.runtime = ManagedModelRuntime.load()
    yield


app = FastAPI(title="Lodge managed model serving", docs_url=None, redoc_url=None, lifespan=lifespan)
_prediction_lock = threading.Lock()


@app.get("/health")
async def health(request: Request) -> dict[str, str]:
    runtime: ManagedModelRuntime = request.app.state.runtime
    return {
        "status": "ready",
        "model_version_id": str(runtime.manifest["model_version_id"]),
        "runtime": str(runtime.manifest["runtime"]["kind"]),
    }


@app.get("/meta")
async def metadata(request: Request) -> dict[str, Any]:
    runtime: ManagedModelRuntime = request.app.state.runtime
    if runtime.manifest["runtime"]["kind"] != "lodge_m3_resolver":
        raise HTTPException(status_code=404, detail="Scorer metadata is not available")
    return {**runtime.runtime.public_meta(), "governed_pair_schema": "identity_evidence_v1"}


class ScoreRequest(BaseModel):
    pairs: list[list[str]] = Field(min_length=1)


@app.post("/score")
def score(body: ScoreRequest, request: Request) -> dict[str, Any]:
    runtime: ManagedModelRuntime = request.app.state.runtime
    if runtime.manifest["runtime"]["kind"] != "lodge_m3_resolver":
        raise HTTPException(status_code=404, detail="Scoring is not available")
    try:
        with _prediction_lock:
            return {"results": runtime.runtime.score(body.pairs)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/predict")
def predict(body: PredictionRequest, request: Request) -> dict[str, Any]:
    return _predict(body, request)


@app.post("/qualification")
def qualify(body: PredictionRequest, request: Request) -> dict[str, Any]:
    size = len(json.dumps(body.rows, separators=(",", ":"), ensure_ascii=False).encode())
    if len(body.rows) != 1 or size > 1_048_576:
        raise HTTPException(413, "Qualification requires one row of at most 1 MiB")
    capture: dict[str, Any] = {}
    return {**_predict(body, request, capture=capture), "capture": capture}


def _predict(
    body: PredictionRequest, request: Request, *, capture: dict[str, Any] | None = None
) -> dict[str, Any]:
    runtime: ManagedModelRuntime = request.app.state.runtime
    if str(body.deployment_id) != os.environ.get("LODGE_MODEL_DEPLOYMENT_ID", ""):
        raise HTTPException(status_code=404, detail="Deployment not found")
    maximum_rows = int(os.environ.get("LODGE_MODEL_MAX_ROWS", "1000"))
    maximum_bytes = int(os.environ.get("LODGE_MODEL_MAX_REQUEST_BYTES", "1048576"))
    encoded_size = len(json.dumps(body.rows, separators=(",", ":"), ensure_ascii=False).encode())
    if len(body.rows) > maximum_rows or encoded_size > maximum_bytes:
        raise HTTPException(status_code=413, detail="Inference payload limit exceeded")
    try:
        with _prediction_lock:
            predictions, telemetry = (
                runtime.predict(body.rows)
                if capture is None
                else runtime.predict(body.rows, capture=capture)
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "request_id": str(body.request_id),
        "deployment_id": str(body.deployment_id),
        "model_version_id": str(runtime.manifest["model_version_id"]),
        "predictions": predictions,
        "telemetry": telemetry,
    }
