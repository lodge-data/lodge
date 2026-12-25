"""Separate per-process counters from shared database telemetry."""

from typing import Literal

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest

# Registration must not call database collectors during application startup.
DATABASE_REGISTRY = CollectorRegistry(auto_describe=False)


def expose_metrics(app: FastAPI) -> None:
    @app.get("/metrics", include_in_schema=False)
    def metrics(scope: Literal["all", "process", "database"] = "all") -> Response:
        # A synchronous endpoint runs expensive database collection and encoding
        # in Starlette's worker pool instead of blocking the API event loop.
        registry = REGISTRY
        if scope == "database":
            registry = DATABASE_REGISTRY
        elif scope == "all":
            # Preserve the original complete endpoint for existing consumers.
            registry = CollectorRegistry(auto_describe=False)
            registry.register(REGISTRY)
            registry.register(DATABASE_REGISTRY)
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
