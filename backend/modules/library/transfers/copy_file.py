"""Copy complete file bytes to an independent, transaction-owned object."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from copy import deepcopy

from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.models.file_asset import FileAsset
from backend.modules.assets import AssetKind
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import evidence, source_or_404
from backend.modules.library.transfers.blob_stream import copy_blob
from backend.modules.library.transfers.copy_configuration import (
    copy_input_scope,
    copy_name,
    record_copy,
)


def clone_file(
    session: Session,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    user: AuthUser,
    job_id: uuid.UUID,
    checkpoint: Callable[[], None],
) -> tuple[FileAsset, frozenset[uuid.UUID]]:
    source_or_404(session, project_id, user, ItemRef("file", source_id), copy=True)
    source = session.exec(
        select(FileAsset).where(FileAsset.id == source_id).with_for_update(read=True)
    ).one()
    captured = evidence(session, project_id, ItemRef("file", source_id), export=False)
    checkpoint()
    target_id = uuid.uuid4()
    key = f"library/copies/{job_id}/{target_id}"
    size = copy_blob(session, source.blob_key, key, source.content_type, checkpoint)
    target = FileAsset(
        id=target_id,
        project_id=project_id,
        tenant_id=source.tenant_id,
        name=copy_name(AssetKind.FILE, source.name, target_id),
        filename=source.filename,
        content_type=source.content_type,
        size_bytes=size,
        blob_key=key,
        content_hash=source.content_hash,
        preview_text=source.preview_text,
        extra_metadata=deepcopy(source.extra_metadata),
        created_by=uuid.UUID(user.user_id) if user.principal_kind == "user" else None,
    )
    with copy_input_scope(session, project_id, user, "file", target.id):
        session.add(target)
        session.flush()
    record_copy(session, AssetKind.FILE, source, target, user, job_id)
    return target, captured
