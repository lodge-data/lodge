"""Network analysis API: graph data, statistics, entity profiles, search, paths."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.network.entities import router as entity_router
from backend.api.network.entity_brief import router as entity_brief_router
from backend.api.network.entity_search import router as entity_search_router
from backend.api.network.entity_timeseries import router as entity_timeseries_router
from backend.api.network.graph import router as graph_router
from backend.api.network.layer_scope import network_layer_scope
from backend.core.network.graph.analysis import build_project_graph

router = APIRouter(prefix="/network", tags=["network"])
router.include_router(graph_router, dependencies=[Depends(network_layer_scope)])
router.include_router(entity_router)
router.include_router(entity_brief_router)
router.include_router(entity_search_router)
router.include_router(entity_timeseries_router)

__all__ = ["build_project_graph", "router"]
