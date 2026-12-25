"""Projection-run health collector coverage for ontology path audits."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.e2e_path_audit.projection.runs import (
    latest_blocked_projection_scope_health,
)


def test_latest_blocked_projection_scope_samples_only_include_active_sources(
    db_session: Session,
) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    active_asset_id = uuid.uuid4()
    archived_asset_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        setup_session.add_all(
            [
                _data_table(
                    project,
                    table_id=active_asset_id,
                    name=f"active_blocked_{active_asset_id.hex}",
                ),
                _data_table(
                    project,
                    table_id=archived_asset_id,
                    name=f"archived_blocked_{archived_asset_id.hex}",
                    archived=True,
                ),
                _projection_run(
                    project,
                    source_asset_id=active_asset_id,
                    status="blocked",
                    failure_summary="Ontology contract incomplete",
                    metadata_json={"contract_blockers": ["missing contract"]},
                ),
                _projection_run(
                    project,
                    source_asset_id=archived_asset_id,
                    status="blocked",
                    failure_summary="Ontology contract incomplete",
                    metadata_json={"contract_blockers": ["archived source"]},
                ),
            ]
        )
        setup_session.commit()

    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        project = audit_session.get(Project, project_id)
        assert project is not None
        blocked = latest_blocked_projection_scope_health(
            audit_session,
            project=project,
            limit=5,
        )

    assert blocked["summary"]["latest_blocked_write_scopes"] == 2
    assert blocked["summary"]["active_source_blocked_write_scopes"] == 1
    assert blocked["summary"]["retired_source_blocked_write_scopes"] == 1
    assert {row["source_asset_id"] for row in blocked["samples"]} == {str(active_asset_id)}
    assert {row["source_asset_id"] for row in blocked["retired_source_samples"]} == {
        str(archived_asset_id)
    }
    assert blocked["samples"][0]["source_lifecycle_status"] == "source_active"
    assert blocked["retired_source_samples"][0]["source_lifecycle_status"] == "source_archived"
    assert blocked["details_truncated"] == 0
    assert blocked["retired_source_details_truncated"] == 0


def _project(session: Session, *, project_id: uuid.UUID, owner_id: uuid.UUID) -> Project:
    user = User(
        id=owner_id,
        email=f"{owner_id}@example.com",
        display_name="Projection Audit Owner",
        hashed_password="x",
    )
    project = Project(id=project_id, name="Projection audit", owner_id=user.id)
    session.add(user)
    session.flush()
    session.add(project)
    session.flush()
    return project


def _data_table(
    project: Project, *, table_id: uuid.UUID, name: str, archived: bool = False
) -> DataTable:
    return DataTable(
        id=table_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_{name}",
        columns=[],
        row_count=0,
        status="active",
        archived_at=datetime.now(timezone.utc) if archived else None,
    )


def _projection_run(
    project: Project,
    *,
    source_asset_id: uuid.UUID,
    status: str,
    failure_summary: str | None,
    metadata_json: dict | None = None,
) -> OntologyProjectionRun:
    return OntologyProjectionRun(
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=source_asset_id,
        projector_id="ontology_contract",
        write_scope=f"contract:datatable:{source_asset_id}:tabular_ontology",
        status=status,
        failure_summary=failure_summary,
        completed_at=datetime.now(timezone.utc),
        metadata_json=metadata_json or {},
    )
