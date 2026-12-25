"""Redeem one complete archive only after restoring its original live viewer."""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from backend.core.db.session import get_session
from backend.core.middleware.resource_metering import admit_request
from backend.core.middleware.tenant_context import set_request_tenant_id
from backend.modules.library.transfers.download import (
    library_download_or_404,
    library_download_scope,
)
from backend.modules.library.transfers.download_tokens import verify_library_download_token
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.read_bindings import BlobViewerUnavailable, viewer_binding_scope
from backend.modules.object_storage.signing import InvalidTokenError
from backend.modules.object_storage.tenant_scoped import project_storage_scope

router = APIRouter(prefix="/library-downloads", tags=["library"])


@router.get("/{token}")
async def redeem_archive(token: str, request: Request) -> StreamingResponse:
    payload = tempfile.TemporaryFile("w+b")
    try:
        claims = verify_library_download_token(token)
        job_id, key = uuid.UUID(claims["job_id"]), claims["key"]
        grant = await asyncio.to_thread(_scope, claims["binding"], job_id, key)
        set_request_tenant_id(request, grant.tenant_id)
        await admit_request(request)
        await asyncio.to_thread(lambda: _stage(claims["binding"], job_id, key, payload))
        payload.seek(0)
    except (
        InvalidTokenError,
        BlobViewerUnavailable,
        ObjectNotFoundError,
        ValueError,
        TypeError,
        KeyError,
    ) as exc:
        payload.close()
        raise HTTPException(404, "Download not found") from exc
    except BaseException:
        payload.close()
        raise

    def chunks():
        try:
            while chunk := payload.read(64 * 1024):
                yield chunk
        finally:
            payload.close()

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="Library.zip"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(payload.close),
    )


def _scope(binding: dict[str, Any], job_id: uuid.UUID, key: str):
    with viewer_binding_scope(binding) as user, get_session() as session:
        return library_download_scope(session, job_id, user, key)


def _stage(binding: dict[str, Any], job_id: uuid.UUID, key: str, payload) -> None:
    with viewer_binding_scope(binding) as user:
        with get_session() as session:
            grant = library_download_or_404(session, job_id, user, key)
        with project_storage_scope(grant.tenant_id, grant.project_id):
            get_object_storage().download_to(grant.key, payload)
        # Long storage reads must not carry an expired source admission out.
        with get_session() as session:
            library_download_or_404(session, job_id, user, key)
