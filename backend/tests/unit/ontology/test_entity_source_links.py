from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.entity_source_links import (
    EntitySourceLinkError,
    attach_entity_sources,
    create_source_extraction_job,
    entity_source_links,
)

pytestmark = pytest.mark.unit


def _source_subject(session: Session, user: User) -> tuple[uuid.UUID, Project, DataTable, Entity]:
    tenant_id = uuid.uuid4()
    project = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=f"source-link-{uuid.uuid4()}",
        owner_id=user.id,
    )
    session.add(project)
    session.flush()
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        display_name="Roster sources",
        pg_table_name=f"source_links_{uuid.uuid4().hex}",
    )
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Resolved Person",
    )
    session.add_all([table, entity])
    session.flush()
    return tenant_id, project, table, entity


def test_attach_entity_sources_is_idempotent_and_preserves_locator(
    db_session: Session, admin_user: User
) -> None:
    tenant_id, project, table, entity = _source_subject(db_session, admin_user)
    assignment = {
        "entity_id": str(entity.id),
        "source_asset_kind": "datatable",
        "source_asset_id": str(table.id),
        "source_locator": {"identity": {"school": "Wisconsin", "season": "2024-25"}},
        "context": {"mapping": "official roster row"},
    }
    emitter = EmitterEnvelope(
        emitter_kind=EMITTER_KIND_USER_DIRECT,
        user_id=admin_user.id,
        tool_name="test.attach_entity_sources",
    )

    first = attach_entity_sources(
        db_session,
        project_id=project.id,
        tenant_id=tenant_id,
        assignments=[assignment],
        emitter=emitter,
    )
    second = attach_entity_sources(
        db_session,
        project_id=project.id,
        tenant_id=tenant_id,
        assignments=[assignment],
        emitter=emitter,
    )
    db_session.flush()

    assert first[0].id == second[0].id
    assert first[0].locator == assignment["source_locator"]
    assert first[0].edge_metadata["context"] == assignment["context"]
    assert entity_source_links(db_session, project_id=project.id, entity_ids=[entity.id]) == [
        first[0]
    ]


def test_attach_entity_sources_rejects_cross_project_subject(
    db_session: Session, admin_user: User
) -> None:
    tenant_id, project, table, _entity = _source_subject(db_session, admin_user)
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=f"other-{uuid.uuid4()}",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    other_entity = Entity(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=other_project.id,
        entity_type="person",
        canonical_name="Other Project Person",
    )
    db_session.add(other_entity)
    db_session.flush()

    with pytest.raises(EntitySourceLinkError, match="active project entity"):
        attach_entity_sources(
            db_session,
            project_id=project.id,
            tenant_id=tenant_id,
            assignments=[
                {
                    "entity_id": str(other_entity.id),
                    "source_asset_kind": "datatable",
                    "source_asset_id": str(table.id),
                    "source_locator": {"row_key": "1"},
                }
            ],
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=admin_user.id,
            ),
        )


def test_attach_entity_sources_requires_extractable_source_unit(
    db_session: Session, admin_user: User
) -> None:
    tenant_id, project, table, entity = _source_subject(db_session, admin_user)
    emitter = EmitterEnvelope(
        emitter_kind=EMITTER_KIND_USER_DIRECT,
        user_id=admin_user.id,
    )

    with pytest.raises(EntitySourceLinkError, match="requires a row_key"):
        attach_entity_sources(
            db_session,
            project_id=project.id,
            tenant_id=tenant_id,
            assignments=[
                {
                    "entity_id": str(entity.id),
                    "source_asset_kind": "datatable",
                    "source_asset_id": str(table.id),
                }
            ],
            emitter=emitter,
        )

    with pytest.raises(EntitySourceLinkError, match="must be document or datatable"):
        attach_entity_sources(
            db_session,
            project_id=project.id,
            tenant_id=tenant_id,
            assignments=[
                {
                    "entity_id": str(entity.id),
                    "source_asset_kind": "file",
                    "source_asset_id": str(uuid.uuid4()),
                }
            ],
            emitter=emitter,
        )


def test_source_extraction_job_persists_exact_link_set(
    db_session: Session, admin_user: User
) -> None:
    tenant_id, project, table, entity = _source_subject(db_session, admin_user)
    links = attach_entity_sources(
        db_session,
        project_id=project.id,
        tenant_id=tenant_id,
        assignments=[
            {
                "entity_id": str(entity.id),
                "source_asset_kind": "datatable",
                "source_asset_id": str(table.id),
                "source_locator": {"row_key": "17"},
            }
        ],
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=admin_user.id,
        ),
    )

    job, created = create_source_extraction_job(
        db_session,
        project_id=project.id,
        tenant_id=tenant_id,
        started_by=admin_user.id,
        links=links,
    )

    assert job.status == "pending"
    assert created is True
    assert job.job_type == "entity_source_fact_extraction"
    assert job.result_details["source_link_ids"] == [str(links[0].id)]

    reused, reused_created = create_source_extraction_job(
        db_session,
        project_id=project.id,
        tenant_id=tenant_id,
        started_by=admin_user.id,
        links=links,
    )
    assert reused.id == job.id
    assert reused_created is False


def test_attach_entity_sources_forks_subject_and_edge_into_active_branch(
    db_session: Session, admin_user: User
) -> None:
    tenant_id, project, table, entity = _source_subject(db_session, admin_user)
    branch = ProjectBranch(
        tenant_id=tenant_id,
        project_id=project.id,
        name=f"source-link-branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    original_entity_id = entity.id

    with selected_branch_scope(branch.id):
        links = attach_entity_sources(
            db_session,
            project_id=project.id,
            tenant_id=tenant_id,
            assignments=[
                {
                    "entity_id": str(original_entity_id),
                    "source_asset_kind": "datatable",
                    "source_asset_id": str(table.id),
                    "source_locator": {"row_key": "branch-row"},
                }
            ],
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=admin_user.id,
            ),
        )
        db_session.flush()

        assert links[0].project_branch_id == branch.id
        assert links[0].downstream_id != original_entity_id
        assert (
            entity_source_links(
                db_session,
                project_id=project.id,
                entity_ids=[links[0].downstream_id],
            )
            == links
        )
