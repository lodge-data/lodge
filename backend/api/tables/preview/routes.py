"""Route entrypoint for DataTable previews, transactions, and column stats."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.tables.preview.column_stats import router as column_stats_router
from backend.api.tables.preview.locate import router as locate_router
from backend.api.tables.preview.preview import router as preview_router
from backend.api.tables.preview.recent import router as recent_router
from backend.api.tables.preview.transactions import router as transactions_router

router = APIRouter()

router.include_router(preview_router)
router.include_router(recent_router)
router.include_router(transactions_router)
router.include_router(column_stats_router)
router.include_router(locate_router)

__all__ = ["router"]
