"""Spreadsheet workspace CRUD."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.spreadsheet_workspace.crud import router as crud_router
from backend.api.spreadsheet_workspace.helpers import (
    _MAX_STATE_JSON_BYTES,
    _preserve_server_lodge_custom,
    _reset_realtime_workbook,
)
from backend.api.spreadsheet_workspace.sync import router as sync_router
from backend.config import settings
from backend.modules.object_storage import get_object_storage

router = APIRouter(tags=["spreadsheet"])
router.include_router(crud_router, prefix="/spreadsheet-workspaces")
router.include_router(sync_router, prefix="/spreadsheet-workspaces")

__all__ = [
    "_MAX_STATE_JSON_BYTES",
    "_preserve_server_lodge_custom",
    "_reset_realtime_workbook",
    "get_object_storage",
    "router",
    "settings",
]
