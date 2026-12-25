"""Copy videos with independent backing bytes and no live pipeline marker ownership."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.models.video import VideoAsset, VideoWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library.authorization import authorize_call
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import evidence, source_or_404
from backend.modules.library.transfers.copy_configuration import (
    copy_input_scope,
    copy_name,
    record_copy,
)
from backend.modules.library.transfers.copy_file import clone_file


def _retain_dependency(
    session: Session,
    project: uuid.UUID,
    user: AuthUser,
    job: uuid.UUID,
    lease: uuid.UUID,
    root_kind: AssetKind,
    source_root: uuid.UUID,
    target_root: uuid.UUID,
    kind: AssetKind,
    source: uuid.UUID,
    target: uuid.UUID,
    captured: frozenset[uuid.UUID],
) -> None:
    params = {
        "project": project,
        "job": job,
        "lease": lease,
        "root": json.dumps(
            {"type": root_kind.value, "source_id": str(source_root), "target_id": str(target_root)}
        ),
        "source": json.dumps(
            {"type": kind.value, "id": str(source), "tuple_ids": sorted(map(str, captured))}
        ),
        "target": json.dumps({"type": kind.value, "id": str(target)}),
    }
    authorize_call(session, user, "transfer_dependency", params)
    session.execute(
        text(
            "SELECT lodge_library_transfer_dependency(:project,:job,:lease,"
            "CAST(:root AS jsonb),CAST(:source AS jsonb),CAST(:target AS jsonb))"
        ),
        params,
    )


def clone_video(
    session: Session,
    project_id: uuid.UUID,
    source_id: uuid.UUID,
    kind: AssetKind,
    user: AuthUser,
    job_id: uuid.UUID,
    lease: uuid.UUID,
    checkpoint: Callable[[], None],
) -> tuple[Any, frozenset[uuid.UUID]]:
    source_or_404(session, project_id, user, ItemRef(kind.value, source_id), copy=True)
    workspace = None
    captured = evidence(session, project_id, ItemRef(kind.value, source_id), export=False)
    if kind == AssetKind.VIDEO_WORKSPACE:
        workspace = session.exec(
            select(VideoWorkspace).where(VideoWorkspace.id == source_id).with_for_update(read=True)
        ).one()
        video_id = workspace.video_id
    else:
        video_id = source_id
    source_or_404(session, project_id, user, ItemRef("video", video_id), copy=True)
    video = session.exec(
        select(VideoAsset).where(VideoAsset.id == video_id).with_for_update(read=True)
    ).one()
    captured |= evidence(session, project_id, ItemRef("video", video_id), export=False)
    annotations = deepcopy(workspace.annotations_json) if workspace else []
    for marker in annotations:
        checkpoint()
        if marker.get("entity_id"):
            entity = ItemRef("entity", uuid.UUID(str(marker["entity_id"])))
            source_or_404(session, project_id, user, entity, copy=False)
            captured |= evidence(session, project_id, entity, export=False)
        marker["id"], marker["source"] = str(uuid.uuid4()), None
    copied_file, file_labels = clone_file(
        session, project_id, video.source_file_id, user, job_id, checkpoint
    )
    captured |= file_labels
    actor = uuid.UUID(user.user_id) if user.principal_kind == "user" else None
    identifier = uuid.uuid4()
    target_video = VideoAsset(
        id=identifier,
        project_id=project_id,
        tenant_id=video.tenant_id,
        name=copy_name(AssetKind.VIDEO, video.name, identifier),
        source_file_id=copied_file.id,
        content_type=video.content_type,
        size_bytes=copied_file.size_bytes,
        duration_seconds=video.duration_seconds,
        width=video.width,
        height=video.height,
        technical_metadata=deepcopy(video.technical_metadata),
        created_by=actor,
    )
    with copy_input_scope(session, project_id, user, "video", identifier):
        session.add(target_video)
        session.flush()
    record_copy(session, AssetKind.VIDEO, video, target_video, user, job_id)
    target: Any = target_video
    if workspace is not None:
        identifier = uuid.uuid4()
        target = VideoWorkspace(
            id=identifier,
            project_id=project_id,
            tenant_id=workspace.tenant_id,
            video_id=target_video.id,
            name=copy_name(kind, workspace.name, identifier),
            description=workspace.description,
            transcript_text=workspace.transcript_text,
            annotations_json=annotations,
            settings_json=deepcopy(workspace.settings_json),
            created_by=actor,
        )
        with copy_input_scope(session, project_id, user, kind.value, identifier):
            session.add(target)
            session.flush()
        record_copy(session, kind, workspace, target, user, job_id)
        _retain_dependency(
            session,
            project_id,
            user,
            job_id,
            lease,
            kind,
            source_id,
            target.id,
            AssetKind.VIDEO,
            video.id,
            target_video.id,
            captured,
        )
    _retain_dependency(
        session,
        project_id,
        user,
        job_id,
        lease,
        kind,
        source_id,
        target.id,
        AssetKind.FILE,
        video.source_file_id,
        copied_file.id,
        captured,
    )
    return target, captured
