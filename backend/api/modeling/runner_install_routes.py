"""What a customer's GPU machine downloads to become a Lodge runner.

The install script is public: it is the same static text for every tenant and
carries no secret. The runner host package is served only to a registered,
enabled runner, authenticated by the token the installer asks for.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.runner_auth import authenticated_runner
from backend.core.db.session import get_control_session
from backend.core.security.tokens import hash_token
from backend.modules.modeling.publication_access import publication_available
from backend.modules.modeling.publications import read_publications
from backend.modules.modeling.runner_host_package import (
    PACKAGE_NAME,
    RunnerHostPackageUnavailable,
    runner_host_package,
    runner_install_script,
)
from backend.modules.modeling.runner_protocol import RunnerIdentity
from backend.modules.modeling.standard_artifacts import (
    require_standard_artifacts,
    standard_artifact_location,
)
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.base import ObjectStorageError

logger = logging.getLogger(__name__)
_MAX_ARTIFACT_RANGE = 8 * 1024 * 1024
_RANGE = re.compile(r"bytes=(\d+)-(\d+)")

router = APIRouter(prefix="/model-runners", tags=["model-runners"], route_class=ModelingRoute)


@router.get("/install.sh", response_class=PlainTextResponse)
async def get_runner_install_script() -> PlainTextResponse:
    script = await run_in_threadpool(runner_install_script)
    return PlainTextResponse(
        script,
        media_type="text/x-shellscript",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/host-package")
async def download_runner_host_package(
    _runner: RunnerIdentity = Depends(authenticated_runner),
) -> Response:
    try:
        package = await run_in_threadpool(runner_host_package)
    except RunnerHostPackageUnavailable as exc:
        logger.error("Cannot serve the runner host package: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "runner_host_package_unavailable",
                "message": "This Lodge deployment cannot serve the runner. Contact Lodge support.",
            },
        ) from exc
    filename = f"{PACKAGE_NAME}-{package.version}.tar.gz"
    return Response(
        content=package.archive,
        media_type="application/gzip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-SHA256": package.sha256,
            "X-Lodge-Runner-Version": package.version,
            "Cache-Control": "no-store",
        },
    )


@router.get("/standard-models")
def list_standard_model_packages(
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> list[dict]:
    if runner.tenant_id is None:
        raise HTTPException(403, "An organization runner is required")
    with get_control_session() as session:
        require_standard_artifacts(session)
        result = []
        for publication in read_publications(session):
            if (
                publication.role not in {"entity_extractor", "resolution_scorer"}
                or not publication_available(session, publication.id)
            ):
                continue
            specification = {
                key: publication.specification[key]
                for key in (
                    "role",
                    "served_model_id",
                    "artifact_sha256",
                    "runtime_identity_sha256",
                    "manifest",
                    "environment_lock",
                )
            }
            payload = json.dumps(
                specification, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode()
            result.append(
                {
                    "id": str(publication.id),
                    "name": publication.name,
                    "role": publication.role,
                    "specification": specification,
                    "specification_sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
        return result


@router.get("/standard-models/{publication_id}/artifacts/{artifact_path:path}")
def download_standard_model_artifact(
    publication_id: uuid.UUID,
    artifact_path: str,
    request: Request,
    byte_range: str | None = Header(default=None, alias="Range"),
    runner: RunnerIdentity = Depends(authenticated_runner),
) -> Response:
    if len(artifact_path) > 4096:
        raise HTTPException(404, "Standard model artifact not found")
    token_hash = hash_token(request.headers["authorization"].removeprefix("Bearer "))

    def authorize() -> dict:
        with get_control_session() as session:
            location = standard_artifact_location(
                session,
                runner=runner,
                token_hash=token_hash,
                publication_id=publication_id,
                path=artifact_path,
            )
            session.commit()
            return location

    location = authorize()
    size = location["size_bytes"]
    if byte_range is None and size <= _MAX_ARTIFACT_RANGE:
        start, end, status_code = 0, size - 1, 200
    else:
        match = _RANGE.fullmatch(byte_range or "")
        if match is None:
            raise HTTPException(416, "A bounded byte range is required")
        start, end = (int(value) for value in match.groups())
        if start > end or end >= size or end - start + 1 > _MAX_ARTIFACT_RANGE:
            raise HTTPException(416, "Artifact byte range is invalid")
        status_code = 206
    try:
        with project_storage_scope(
            uuid.UUID(location["tenant_id"]), uuid.UUID(location["project_id"])
        ):
            reader = get_object_storage().range_reader(location["key"])
            if reader.size != size:
                raise HTTPException(409, "Standard model artifact size changed")
            data = reader.read(start, end - start + 1)
    except (ObjectStorageError, NotImplementedError, OSError) as exc:
        logger.exception("Unable to read a standard model artifact")
        raise HTTPException(503, "Standard model artifact is temporarily unavailable") from exc
    if len(data) != end - start + 1:
        raise HTTPException(409, "Standard model artifact range is incomplete")
    if authorize() != location:
        raise HTTPException(409, "Standard model publication changed during download")
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "X-Content-SHA256": location["sha256"],
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return Response(
        content=data,
        media_type="application/octet-stream",
        status_code=status_code,
        headers=headers,
    )
