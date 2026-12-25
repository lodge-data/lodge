"""Materialization events a project-branch merge carries to Main."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_materializations import (
    promote_materialization_history,
    promote_referenced_materializations,
)


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Materialization lineage",
        clock_at=utcnow(),
        status="active",
    )
    db_session.add(branch)
    db_session.flush()
    return branch


def test_promotes_only_materializations_referenced_from_main(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    promoted_source = AssetMaterialization(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        asset_kind="datatable",
        asset_id=project.id,
    )
    branch_only_source = AssetMaterialization(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        asset_kind="datatable",
        asset_id=branch.id,
    )
    main_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="school",
        canonical_name="Main school",
        aliases=[],
        properties={},
        source_materialization_id=promoted_source.id,
    )
    branch_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="school",
        canonical_name="Branch school",
        aliases=[],
        properties={},
        source_materialization_id=branch_only_source.id,
    )
    db_session.add_all([promoted_source, branch_only_source, main_entity, branch_entity])
    db_session.info["allow_project_branch_promotion"] = True
    try:
        db_session.flush()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)

    with project_branch_scope(branch.id):
        db_session.info["allow_project_branch_promotion"] = True
        try:
            promoted = promote_referenced_materializations(db_session, branch.id)
        finally:
            db_session.info.pop("allow_project_branch_promotion", None)

    assert promoted == 1
    promoted_source_id = promoted_source.id
    branch_only_source_id = branch_only_source.id
    branch_id = branch.id
    db_session.expire_all()
    assert db_session.get(AssetMaterialization, promoted_source_id).project_branch_id is None
    with project_branch_scope(branch_id):
        assert (
            db_session.get(AssetMaterialization, branch_only_source_id).project_branch_id
            == branch_id
        )


def _entry(kind: str, resource_id: uuid.UUID, logical_id: uuid.UUID, change: str = "created"):
    return MergeCommitEntry(uuid.uuid4(), kind, resource_id, logical_id, kind, change, "")


def test_promoted_assets_bring_their_materialization_history_to_main(
    db_session: Session,
    project: Project,
) -> None:
    """Created assets keep their ids, a working copy's events land on its Main id,
    and nothing else moves: deleted resources, graph rows, unpromoted assets."""

    branch = _branch(db_session, project)
    created, copy, main_row, deleted, entity, unpromoted = (uuid.uuid4() for _ in range(6))
    produced = utcnow() - timedelta(days=3)

    def event(kind: str, asset_id: uuid.UUID) -> uuid.UUID:
        row = AssetMaterialization(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            asset_kind=kind,
            asset_id=asset_id,
            emitted_at=produced,
        )
        db_session.add(row)
        return row.id

    events = {
        "created": event("datatable", created),
        "created_again": event("datatable", created),
        "copy": event("file", copy),
        "deleted": event("datatable", deleted),
        "entity": event("entity", entity),
        "unpromoted": event("datatable", unpromoted),
    }
    with project_branch_scope(branch.id):
        db_session.flush()
    changes = [
        _entry("datatable", created, created),
        _entry("file", copy, main_row, "updated"),
        _entry("datatable", deleted, deleted, "deleted"),
        _entry("entity", entity, entity),
    ]

    with project_branch_scope(branch.id):
        db_session.info["allow_project_branch_promotion"] = True
        try:
            promoted = promote_materialization_history(db_session, branch.id, changes)
        finally:
            db_session.info.pop("allow_project_branch_promotion", None)

    assert promoted == 3
    branch_id = branch.id
    db_session.expire_all()
    rows = {
        name: db_session.get(
            AssetMaterialization,
            event_id,
            execution_options={"include_all_project_branches": True},
        )
        for name, event_id in events.items()
    }
    for name in ("created", "created_again", "copy"):
        assert rows[name].project_branch_id is None, name
        # The real production time, not the merge's.
        assert rows[name].emitted_at == produced, name
    assert rows["created"].asset_id == created
    assert rows["copy"].asset_id == main_row
    for name in ("deleted", "entity", "unpromoted"):
        assert rows[name].project_branch_id == branch_id, name
