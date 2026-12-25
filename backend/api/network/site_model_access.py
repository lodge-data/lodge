"""Shared authorization boundary for governed site-model routes."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import col, or_, select

from backend.api.deps import (
    ProjectPolicyOperation,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import capability_mutates
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.spatial.site_model_scope import visible_site_model_query
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.spatial.merged_identities import spatial_identity_fold
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.data_access.rules import AccessOperation


def _require_entity_operation(
    session, project: Project, entity_ids: set[uuid.UUID], operation: AccessOperation
) -> None:
    """Refuse a non-read ``operation`` on already-read entities with the missing-entity 404."""
    if operation == "read":
        return
    try:
        for entity_id in sorted(entity_ids, key=str):
            require_operation(session, project.id, AssetKind.ENTITY, entity_id, operation)
    except OperationRefused as exc:
        raise HTTPException(status_code=404, detail="Entity not found") from exc


def _visible_site_model_entity(
    session,
    *,
    project: Project,
    entity_id: uuid.UUID,
    operation: AccessOperation = "read",
) -> Entity:
    """The live entity the caller may read (and on a public read, see released), or 404.

    An id a merge took away answers as the entity it folds onto, so the
    returned entity is the one callers must key spatial reads and writes by.
    A member that may not fold answers as itself; its Main row is archived by
    the merge, not deleted, so that alone does not make it unavailable.

    A site-model change is a change to the entity it models, so a mutating
    caller passes ``operation="write"`` and must also satisfy its write rules.
    """
    fold = spatial_identity_fold(session, project_id=project.id, entity_ids=[entity_id])
    entity = session.get(Entity, fold.of(entity_id))
    if (
        entity is None
        or entity.project_id != project.id
        or entity.tenant_id != project.tenant_id
        or (
            entity.archived_at is not None
            # A merged-away member that may not fold keeps its site models to
            # read; nothing new is written to an archived record.
            and (entity.id not in fold.merged_away or operation == "write")
        )
        or hidden_ids(session, project.id, AssetKind.ENTITY, [entity.id])
    ):
        raise HTTPException(status_code=404, detail="Entity not found")
    _require_entity_operation(session, project, {entity.id}, operation)
    return entity


def _require_site_model_entities(
    session,
    *,
    project: Project,
    entity_ids: set[uuid.UUID],
    operation: AccessOperation = "read",
) -> None:
    """``_visible_site_model_entity`` for a batch, checked on the ids' fold targets."""
    if not entity_ids:
        return
    fold = spatial_identity_fold(session, project_id=project.id, entity_ids=entity_ids)
    targets = {fold.of(entity_id) for entity_id in entity_ids}
    live = set(
        session.exec(
            select(Entity.id)
            .where(col(Entity.id).in_(targets))
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.tenant_id).is_not_distinct_from(project.tenant_id))
            .where(or_(col(Entity.archived_at).is_(None), col(Entity.id).in_(fold.merged_away)))
        ).all()
    )
    if live != targets or hidden_ids(session, project.id, AssetKind.ENTITY, live):
        raise HTTPException(status_code=404, detail="Entity not found")
    _require_entity_operation(session, project, live, operation)


def _require_visible_files(session, *, project: Project, file_ids: set[uuid.UUID]) -> None:
    """Refuse bytes derived from source files the caller cannot read.

    Site-model tiles and entity meshes are validated copies of an uploaded
    file. Serving them discloses that file, so its own read requirements apply
    in addition to the modelled entity's.
    """
    if file_ids and hidden_ids(session, project.id, AssetKind.FILE, file_ids):
        raise HTTPException(status_code=404, detail="Site-model asset not found")


def _load_site_model(
    session,
    *,
    model_id: uuid.UUID,
    user: AuthUser,
    required_capability: str,
    allow_inherited_write: bool = False,
) -> tuple[SiteModelVersion, Project, frozenset[str]]:
    model = session.exec(visible_site_model_query(model_id)).first()
    if model is None:
        raise HTTPException(status_code=404, detail="Site model not found")
    if (
        capability_mutates(required_capability)
        and model.project_branch_id != current_project_branch_id()
        and not allow_inherited_write
    ):
        raise HTTPException(status_code=409, detail="Create a branch revision before editing Main")
    authz = verify_project_capability(session, model.project_id, user, required_capability)
    verify_project_export_controls(
        session,
        model.project_id,
        user=user,
        operation=(
            ProjectPolicyOperation.ASSET_WRITE_CONTENT
            if capability_mutates(required_capability)
            else ProjectPolicyOperation.ASSET_READ_CONTENT
        ),
    )
    project = session.get(Project, model.project_id)
    if project is None or model.tenant_id != project.tenant_id:
        raise HTTPException(status_code=404, detail="Site model not found")
    _visible_site_model_entity(
        session,
        project=project,
        entity_id=model.facility_entity_id,
        operation="write" if capability_mutates(required_capability) else "read",
    )
    return model, project, authz.capabilities


__all__ = [
    "_load_site_model",
    "_require_site_model_entities",
    "_require_visible_files",
    "_visible_site_model_entity",
]
