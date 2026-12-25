"""Identity, enterprise, document, and document-workspace routers."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.auth import router as auth_router
from backend.api.auth.google import router as auth_google_router
from backend.api.auth.mfa import router as auth_mfa_router
from backend.api.auth.microsoft import router as auth_microsoft_router
from backend.api.auth.webauthn import router as auth_webauthn_router
from backend.api.document_workspaces.attachments import (
    router as document_workspace_attachments_router,
)
from backend.api.document_workspaces.edit_sessions import (
    router as document_workspace_edit_sessions_router,
)
from backend.api.document_workspaces.router import (
    project_router as document_workspaces_project_router,
)
from backend.api.document_workspaces.router import router as document_workspaces_router
from backend.api.document_workspaces.wopi import router as wopi_router
from backend.api.documents import router as documents_router
from backend.api.documents.consents import router as document_consents_router
from backend.api.documents.versions import router as document_versions_router
from backend.api.files import router as files_router
from backend.core.enterprise_hooks import enterprise_routers


def routers() -> tuple[APIRouter, ...]:
    return (
        auth_router,
        auth_mfa_router,
        auth_google_router,
        auth_microsoft_router,
        auth_webauthn_router,
        *enterprise_routers(),
        documents_router,
        files_router,
        document_versions_router,
        document_consents_router,
        document_workspaces_project_router,
        document_workspace_attachments_router,
        document_workspace_edit_sessions_router,
        document_workspaces_router,
        wopi_router,
    )
