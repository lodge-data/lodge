"""Authenticated Azure Container Apps HTTP surface for one immutable model version."""

from __future__ import annotations

import json
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from lodge_model_serving.runtime import ModelRuntime


class PredictionRequest(BaseModel):
    request_id: uuid.UUID
    deployment_id: uuid.UUID
    rows: list[dict[str, Any]] = Field(min_length=1)


class PredictionResponse(BaseModel):
    request_id: uuid.UUID
    deployment_id: uuid.UUID
    model_version_id: uuid.UUID
    predictions: list[dict[str, Any]]
    telemetry: dict[str, Any]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.runtime = ModelRuntime.load()
    yield


app = FastAPI(title="Lodge model serving", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/health")
async def health(request: Request) -> dict[str, str]:
    runtime: ModelRuntime = request.app.state.runtime
    return {
        "status": "ready",
        "model_version_id": str(runtime.manifest["model_version_id"]),
        "artifact_sha256": str(runtime.manifest["artifact"]["sha256"]),
    }


@app.post("/predict", response_model=PredictionResponse)
async def predict(body: PredictionRequest, request: Request) -> PredictionResponse:
    runtime: ModelRuntime = request.app.state.runtime
    expected_deployment = os.environ.get("LODGE_MODEL_DEPLOYMENT_ID", "")
    if str(body.deployment_id) != expected_deployment:
        raise HTTPException(status_code=404, detail="Deployment not found")
    maximum_rows = int(os.environ.get("LODGE_MODEL_MAX_ROWS", "1000"))
    maximum_bytes = int(os.environ.get("LODGE_MODEL_MAX_REQUEST_BYTES", "1048576"))
    if len(body.rows) > maximum_rows:
        raise HTTPException(status_code=413, detail="Inference row limit exceeded")
    encoded_size = len(json.dumps(body.rows, separators=(",", ":"), ensure_ascii=False).encode())
    if encoded_size > maximum_bytes:
        raise HTTPException(status_code=413, detail="Inference payload limit exceeded")
    try:
        predictions, telemetry = runtime.predict(body.rows)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return PredictionResponse(
        request_id=body.request_id,
        deployment_id=body.deployment_id,
        model_version_id=uuid.UUID(str(runtime.manifest["model_version_id"])),
        predictions=predictions,
        telemetry=telemetry,
    )
