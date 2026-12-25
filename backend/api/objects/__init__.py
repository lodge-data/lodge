"""Redeem signed object capabilities through the metered download boundary."""

from __future__ import annotations

import asyncio
import tempfile
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from backend.config import settings
from backend.core.middleware.resource_metering import admit_request
from backend.core.middleware.tenant_context import set_request_tenant_id
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.object_storage import (
    LocalFilesystemBackend,
    ObjectNotFoundError,
    get_object_storage,
)
from backend.modules.object_storage.download_tokens import PREFIX, verify_resource_download_token
from backend.modules.object_storage.factory import object_signing_secret
from backend.modules.object_storage.signing import InvalidTokenError, verify_download_token

router = APIRouter(prefix="/objects", tags=["objects"])


@router.get("/{token}")
async def download_via_token(token: str, request: Request) -> StreamingResponse:
    secret = object_signing_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="Signed downloads are not configured")
    backend = get_object_storage()
    try:
        if token.startswith(PREFIX):
            key, tenant_id = verify_resource_download_token(token, secret=secret)
        else:
            # Preserve outstanding local capabilities; their signature still
            # authorizes only the original object, never a cloud account.
            local = backend
            while hasattr(local, "_inner"):
                local = local._inner
            if not isinstance(local, LocalFilesystemBackend):
                raise InvalidTokenError("Legacy local download requires local storage")
            key = verify_download_token(token, secret=secret)
            tenant_id = None
            if settings.object_storage_tenant_scoped:
                parts = key.split("/", 2)
                if len(parts) != 3 or parts[0] != "tenants":
                    raise InvalidTokenError("Legacy download has no tenant scope")
                tenant_id, key = uuid.UUID(parts[1]), parts[2]
    except (InvalidTokenError, ValueError) as exc:
        raise HTTPException(status_code=403, detail="invalid token") from exc
    set_request_tenant_id(request, tenant_id)
    await admit_request(request)
    payload = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        await asyncio.to_thread(backend.download_to, key, payload)
        payload.seek(0)
    except ObjectNotFoundError as exc:
        payload.close()
        raise HTTPException(status_code=403, detail="invalid token") from exc
    except AdmissionRefused as exc:
        payload.close()
        raise HTTPException(
            status_code=429, detail="Storage operation allowance exhausted"
        ) from exc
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
        chunks(), media_type="application/octet-stream", background=BackgroundTask(payload.close)
    )
