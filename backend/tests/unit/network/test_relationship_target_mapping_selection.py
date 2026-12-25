"""A shared source table must not select a different identity domain."""

import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.targets import _lookup_target_mapping
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


def test_table_target_does_not_select_other_branch_mapping(
    db_session: Session, project: Project
) -> None:
    table, main = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["venue_id"]
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="Other branch", clock_at=utcnow()
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        other = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            datatable_id=table.id,
            version=20,
            name="Branch venue",
            status="active",
            schema_fingerprint="test",
            mapping_config=main.mapping_config,
        )
        db_session.add(other)
        db_session.commit()
    rel = {
        "target_datatable_id": str(table.id),
        "target_entity_type": "venue",
        "target_identity_columns": ["venue_id"],
    }
    assert (
        _lookup_target_mapping(
            db_session, project_id=project.id, tenant_id=project.tenant_id, rel=rel
        )
        == main
    )
    with selected_branch_scope(branch.id):
        assert (
            _lookup_target_mapping(
                db_session, project_id=project.id, tenant_id=project.tenant_id, rel=rel
            )
            == other
        )


def test_table_target_selects_compatible_mapping_not_newest_other_type(
    db_session: Session, project: Project
) -> None:
    table, venue = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["venue_id"]
    )
    for version, entity_type, columns in [
        (16, "game", ["game_id"]),
        (17, "venue", ["different_id"]),
    ]:
        db_session.add(
            TabularOntologyMapping(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                version=version,
                name=f"{entity_type} {version}",
                status="active",
                schema_fingerprint="test",
                mapping_config={"entity_type": entity_type, "identity_columns": columns},
            )
        )
    db_session.flush()
    rel = {
        "target_datatable_id": str(table.id),
        "target_entity_type": "venue",
        "target_identity_columns": ["venue_id"],
    }
    selected = _lookup_target_mapping(
        db_session, project_id=project.id, tenant_id=project.tenant_id, rel=rel
    )
    assert selected is not None and selected.id == venue.id
    newer = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=18,
        name="New compatible mapping",
        status="active",
        schema_fingerprint="test",
        mapping_config=venue.mapping_config,
    )
    db_session.add(newer)
    db_session.flush()
    assert (
        _lookup_target_mapping(
            db_session, project_id=project.id, tenant_id=project.tenant_id, rel=rel
        )
        == newer
    )
    assert (
        _lookup_target_mapping(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rel={**rel, "target_mapping_id": str(venue.id)},
        )
        == venue
    )
    newer.status = "retired"
    db_session.add(newer)
    db_session.flush()
    assert (
        _lookup_target_mapping(
            db_session, project_id=project.id, tenant_id=project.tenant_id, rel=rel
        )
        == venue
    )
    assert (
        _lookup_target_mapping(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rel={**rel, "target_entity_type": "unmapped"},
        )
        is None
    )
    assert (
        _lookup_target_mapping(
            db_session, project_id=uuid.uuid4(), tenant_id=project.tenant_id, rel=rel
        )
        is None
    )
    assert (
        _lookup_target_mapping(db_session, project_id=project.id, tenant_id=uuid.uuid4(), rel=rel)
        is None
    )


def test_table_target_checks_completed_predecessors_in_one_query(
    db_session: Session, project: Project
) -> None:
    table, oldest = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["venue_id"]
    )
    oldest.status = "superseded"
    for version in range(2, 8):
        db_session.add(
            TabularOntologyMapping(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                version=version,
                name=f"Venue {version}",
                status="active" if version == 7 else "superseded",
                schema_fingerprint="test-schema",
                mapping_config=oldest.mapping_config,
            )
        )
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=oldest.id,
            schema_fingerprint="test-schema",
            status="completed",
        )
    )
    db_session.flush()

    statements: list[str] = []
    connection = db_session.connection()

    def record(_connection, _cursor, statement, _params, _context, _many) -> None:
        if "tabular_ontology_materialization_runs" in statement:
            statements.append(statement)

    event.listen(connection, "before_cursor_execute", record)
    try:
        selected = _lookup_target_mapping(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rel={
                "target_datatable_id": str(table.id),
                "target_entity_type": "venue",
                "target_identity_columns": ["venue_id"],
            },
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)
    assert selected is not None and selected.id == oldest.id
    assert len(statements) == 2


@pytest.mark.parametrize(
    "overrides", [{"target_entity_type": "game"}, {"target_identity_columns": ["game_id"]}]
)
def test_explicit_target_rejects_incompatible_identity_domain(
    db_session: Session, project: Project, overrides: dict
) -> None:
    _, venue = source_mapping(
        db_session, project, entity_type="venue", identity_columns=["venue_id"]
    )
    with pytest.raises(MappingValidationError, match="does not match"):
        _lookup_target_mapping(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            rel={
                "target_mapping_id": str(venue.id),
                "target_entity_type": "venue",
                "target_identity_columns": ["venue_id"],
                **overrides,
            },
        )
