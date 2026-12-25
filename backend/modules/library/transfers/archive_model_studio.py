"""Stream the project model portfolio with complete current authored model sources."""

from __future__ import annotations

import json
import tempfile
import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
    visible_scoped_row_or_none,
)
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.modules.assets import AssetKind
from backend.modules.library.transfers.archive_access import ArchiveAccess
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.archive_model import export_model_history
from backend.modules.library.transfers.model_access import finish_snapshots, retain_snapshot
from backend.modules.modeling.contracts import ModelVersionRead
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.source_draft import load_tree, source_key
from backend.modules.object_storage import project_storage_scope


def _head(model: ModelAsset) -> tuple:
    return (
        model.config_version,
        model.source_revision,
        model.source_sha256,
        model.updated_at,
        model.archived_at,
    )


def model_source(
    session: Session, model: ModelAsset, path: str, writer: ArchiveWriter, snapshots: list[dict]
) -> tuple:
    """The model row and its complete current authored source, pinned to one head."""
    head = _head(model)
    writer.json(path + "/model.json", model.model_dump())
    try:
        tree = load_tree(model)
        if tree is not None:
            writer.blob(
                path + "/source.json",
                source_key(model.id, tree.revision),
                expected_sha256=model.source_sha256,
            )
            if tree.base_version_id is not None:
                version = visible_scoped_row_or_none(session, ModelVersion, tree.base_version_id)
                if (
                    version is None
                    or version.model_id != model.id
                    or version.project_id != model.project_id
                    or version.tenant_id != model.tenant_id
                ):
                    raise HTTPException(404, "The model's original base is unavailable")
                retain_snapshot(session, "version", version.id, snapshots)
                writer.json(
                    path + "/source-base.json",
                    ModelVersionRead.model_validate(version).model_dump(mode="json"),
                )
                writer.blob(
                    path + "/source-base-bundle",
                    version.artifact_key,
                    expected_sha256=version.artifact_sha256,
                    expected_size=version.artifact_size_bytes,
                )
                writer.blob(
                    path + "/source-base-manifest.json",
                    version.manifest_key,
                    expected_sha256=version.manifest_sha256,
                )
    except (ModelAdmissionError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(409, "The model's complete source is unavailable") from exc
    fresh = session.exec(
        select(ModelAsset)
        .where(ModelAsset.id == model.id)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if fresh is None or _head(fresh) != head:
        raise HTTPException(409, "The model changed during its export")
    return head


def export_model_studio(
    session: Session,
    project: uuid.UUID,
    identity: uuid.UUID,
    user: AuthUser,
    base: str,
    writer: ArchiveWriter,
) -> dict[str, Any]:
    access = ArchiveAccess(session, project, user)
    source = access.load(AssetKind.MODEL_STUDIO, identity)
    writer.json(
        base + "/workspace.json",
        {
            "project_id": source.id,
            "name": source.name,
            "description": source.description,
            "project_branch_id": current_project_branch_id(),
            "content": "complete model portfolio and history, including archived models",
        },
    )
    heads: dict[uuid.UUID, tuple] = {}
    snapshots: list[dict] = []
    after: uuid.UUID | None = None
    with (
        project_storage_scope(source.tenant_id, project),
        tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as index,
    ):
        while True:
            writer.checkpoint()
            query = select(ModelAsset).where(
                ModelAsset.project_id == project,
                col(ModelAsset.tenant_id).is_not_distinct_from(source.tenant_id),
                exact_branch_scope_clause(ModelAsset),
            )
            if after is not None:
                query = query.where(col(ModelAsset.id) > after)
            models = session.exec(query.order_by(col(ModelAsset.id)).limit(100)).all()
            if not models:
                break
            for model in models:
                writer.checkpoint()
                model = access.load(AssetKind.MODEL, model.id)
                path = base + "/models/" + str(model.id)
                heads[model.id] = model_source(session, model, path, writer, snapshots)
                export_model_history(
                    session,
                    model,
                    path,
                    writer,
                    lambda kind, identity: access.load(kind, identity),
                    snapshots,
                )
                index.write(
                    json.dumps({"id": str(model.id), "name": model.name, "path": path}).encode()
                    + b"\n"
                )
            after = models[-1].id
        index.seek(0)
        writer.rows(base + "/models.json", (json.loads(line) for line in index))
    access.tuple_ids.update(finish_snapshots(session, snapshots))
    receipt = access.finish()
    receipt["model_snapshots"] = snapshots
    remaining = set(heads)
    current_ids = session.exec(
        select(ModelAsset.id)
        .where(
            ModelAsset.project_id == project,
            col(ModelAsset.tenant_id).is_not_distinct_from(source.tenant_id),
            exact_branch_scope_clause(ModelAsset),
        )
        .execution_options(stream_results=True, yield_per=100)
    )
    try:
        for model_id in current_ids:
            if model_id not in remaining:
                raise HTTPException(409, "The model portfolio changed during its export")
            remaining.remove(model_id)
    finally:
        current_ids.close()
    if remaining:
        raise HTTPException(409, "The model portfolio changed during its export")
    for model_id, expected in heads.items():
        current = session.get(ModelAsset, model_id)
        if current is None or _head(current) != expected:
            raise HTTPException(409, "The model changed during its export")
    return receipt
