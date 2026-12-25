"""Editable document workspace endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.document_workspaces.helpers import (
    _add_source_workspace,
    _audit_source_open,
    _document_text,
    _source_document_for_workspace,
    _verify_workspace,
)
from backend.api.document_workspaces.project import project_router as project_routes
from backend.api.document_workspaces.schemas import DocumentWorkspaceSummaryRead
from backend.api.document_workspaces.versions import router as version_routes
from backend.api.document_workspaces.workspaces import router as workspace_routes

router = APIRouter(tags=["document-workspaces"])
router.include_router(workspace_routes, prefix="/document-workspaces")
router.include_router(version_routes, prefix="/document-workspaces")

project_router = APIRouter(tags=["document-workspaces"])
project_router.include_router(project_routes, prefix="/projects/{project_id}/document-workspaces")

__all__ = [
    "DocumentWorkspaceSummaryRead",
    "_add_source_workspace",
    "_audit_source_open",
    "_document_text",
    "_source_document_for_workspace",
    "_verify_workspace",
    "project_router",
    "router",
]
