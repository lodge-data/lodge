"""CRUD and workbook action routes for spreadsheet workspaces."""

from fastapi import APIRouter

from backend.api.spreadsheet_workspace.crud.actions import (
    apply_spreadsheet_workspace_action,
)
from backend.api.spreadsheet_workspace.crud.actions import (
    router as actions_router,
)
from backend.api.spreadsheet_workspace.crud.create import (
    create_spreadsheet_workspace,
)
from backend.api.spreadsheet_workspace.crud.create import (
    router as create_router,
)
from backend.api.spreadsheet_workspace.crud.delete import (
    delete_spreadsheet_workspace,
)
from backend.api.spreadsheet_workspace.crud.delete import (
    router as delete_router,
)
from backend.api.spreadsheet_workspace.crud.read import (
    get_spreadsheet_workspace,
    list_spreadsheet_workspaces,
)
from backend.api.spreadsheet_workspace.crud.read import (
    router as read_router,
)
from backend.api.spreadsheet_workspace.crud.update import (
    router as update_router,
)
from backend.api.spreadsheet_workspace.crud.update import (
    update_spreadsheet_workspace,
)

router = APIRouter()
for child_router in (
    create_router,
    read_router,
    update_router,
    actions_router,
    delete_router,
):
    router.routes.extend(child_router.routes)

__all__ = [
    "apply_spreadsheet_workspace_action",
    "create_spreadsheet_workspace",
    "delete_spreadsheet_workspace",
    "get_spreadsheet_workspace",
    "list_spreadsheet_workspaces",
    "router",
    "update_spreadsheet_workspace",
]
