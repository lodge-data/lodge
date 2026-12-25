"""A pipeline export carries only what its initiating actor may read and export.

The row lands in a run-output asset that downloads as CSV/JSON/XLSX, materializes
into a DataTable and reaches agent prompts, so a value that leaks here leaks into
artifacts that outlive every gate. The node reads as the run's actor (row-level
security) and applies the canonical ``export`` operation to records and fields.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import ontology_operation_runtime
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.ontology_operation_runtime import (
    dispatch_ontology_operation_node,
)
from backend.modules.permissions.data_access.record_admission import assert_governed
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project, name: str, **properties) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name=name,
        properties=properties,
    )
    session.add(entity)
    session.flush()
    return entity


def _export(session: Session, project: Project, config: dict) -> list[dict]:
    from backend.tests.support.pipeline_writebacks import _persist_notification_run

    run_node = _persist_notification_run(session, project, config={})
    run_node.node_key = "select_entities"
    run_node.node_type = "ontology_query"
    with owner_role(session):
        session.add(run_node)
        session.flush()
    dispatch_ontology_operation_node(
        session,
        project=project,
        definition_node=ExecutionNode(
            node_key="select_entities",
            node_type="ontology_query",
            config={"include_operations": False, "limit": 50, **config},
            dependencies=[],
            enabled=True,
        ),
        run_node=run_node,
        run_nodes={"select_entities": run_node},
        actor_id=project.owner_id,
        now=datetime.now(timezone.utc),
    )
    session.expunge(run_node)
    return list(run_node.output_assets[0]["rows"])


def _actor(project: Project) -> AccessPrincipal:
    return AccessPrincipal("user", str(project.owner_id))


def _ids(rows: list[dict]) -> set[str]:
    return {row["entity_id"] for row in rows}


def test_more_matches_than_the_limit_fails_instead_of_truncating(
    db_session: Session, project: Project
) -> None:
    for number in range(4):
        _entity(db_session, project, f"Record {number}")

    with pytest.raises(ManagedPipelineValidationError) as raised:
        _export(db_session, project, {"limit": 3})

    message = str(raised.value)
    assert "configured limit of 3" in message
    assert "Raise limit (maximum 50,000)" in message
    assert "narrow" in message


def test_exactly_the_limit_in_matches_succeeds_with_every_record(
    db_session: Session, project: Project
) -> None:
    created = {str(_entity(db_session, project, f"Record {n}").id) for n in range(3)}

    assert _ids(_export(db_session, project, {"limit": 3})) == created


def test_a_failure_at_the_maximum_limit_says_it_cannot_be_raised(
    db_session: Session, project: Project, monkeypatch
) -> None:
    from backend.modules.managed_pipelines import ontology_query_filters

    monkeypatch.setattr(ontology_query_filters, "ONTOLOGY_QUERY_MAX_LIMIT", 2)
    monkeypatch.setattr(ontology_operation_runtime, "ONTOLOGY_QUERY_MAX_LIMIT", 2)
    for number in range(3):
        _entity(db_session, project, f"Record {number}")

    with pytest.raises(ManagedPipelineValidationError, match="already at its maximum of 2"):
        _export(db_session, project, {"limit": 2})


def test_a_read_restricted_record_is_exported_only_to_an_entitled_actor(
    db_session: Session, project: Project
) -> None:
    open_record = _entity(db_session, project, "Open")
    staff_only = _entity(db_session, project, "Staff only")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, staff_only.id, "staff")

    assert _ids(_export(db_session, project, {})) == {str(open_record.id)}

    grant_principal(db_session, defined, _actor(project), "staff")
    assert _ids(_export(db_session, project, {})) == {str(open_record.id), str(staff_only.id)}


def test_an_export_only_record_restriction_leaves_reads_open_but_drops_the_row(
    db_session: Session, project: Project
) -> None:
    defined = define_dimension(db_session, project, "team", ["exporters"])
    refused = [_entity(db_session, project, f"Readable, not exportable {n}") for n in range(10)]
    for record in refused:
        restrict_operation(db_session, defined, "entity", record.id, "export", "exporters")
    readable = refused[0]
    exportable = _entity(db_session, project, "Exportable")

    # Ordinary read still works for the same principal.
    with ontology_operation_runtime._actor_reader(db_session, project, project.owner_id) as reader:
        assert (
            reader.scalar(
                text("SELECT canonical_name FROM entities WHERE id = :id"), {"id": readable.id}
            )
            == "Readable, not exportable 0"
        )
    # Refused before the LIMIT, absent rather than blanked: ten refused records
    # written first cannot take the only slot from the exportable one.
    assert _ids(_export(db_session, project, {"limit": 1})) == {str(exportable.id)}

    grant_principal(db_session, defined, _actor(project), "exporters")
    assert _ids(_export(db_session, project, {})) == {
        str(exportable.id),
        *(str(record.id) for record in refused),
    }


def test_an_export_only_field_restriction_drops_the_value_and_keeps_the_row(
    db_session: Session, project: Project
) -> None:
    person = _entity(db_session, project, "Jane Roe", ssn="123-45-6789", city="Madison")
    defined = define_dimension(db_session, project, "team", ["hr"])
    restrict_operation(
        db_session, defined, "entity", person.id, "export", "hr", property_name="ssn"
    )

    (row,) = [row for row in _export(db_session, project, {}) if row["entity_id"] == str(person.id)]
    assert row["canonical_name"] == "Jane Roe"
    assert row["properties"] == {"city": "Madison"}
    assert "123-45-6789" not in repr(row)

    grant_principal(db_session, defined, _actor(project), "hr")
    (row,) = [row for row in _export(db_session, project, {}) if row["entity_id"] == str(person.id)]
    assert row["properties"] == {"city": "Madison", "ssn": "123-45-6789"}


def test_a_link_to_a_record_the_actor_may_not_export_selects_nothing(
    db_session: Session, project: Project
) -> None:
    school = _entity(db_session, project, "Public school")
    student = _entity(db_session, project, "Student")
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=school.id,
            to_entity_id=student.id,
            relationship_type="enrolls",
        )
    )
    db_session.flush()
    defined = define_dimension(db_session, project, "team", ["registrar"])
    restrict_operation(db_session, defined, "entity", student.id, "export", "registrar")
    config = {"linked_to": {"target_entity_id": str(student.id)}}

    assert str(school.id) not in _ids(_export(db_session, project, config))

    grant_principal(db_session, defined, _actor(project), "registrar")
    assert str(school.id) in _ids(_export(db_session, project, config))


def test_a_privileged_worker_connection_is_never_the_export_reader(
    db_session: Session, project: Project, engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a system worker scope the node opens a governed runtime connection."""
    opened: list[Session] = []

    def runtime_session() -> Session:
        opened.append(Session(engine))
        return opened[-1]

    monkeypatch.setattr("backend.workers.runtime.get_session", runtime_session)
    with owner_role(db_session):
        with ontology_operation_runtime._actor_reader(
            db_session, project, project.owner_id
        ) as reader:
            assert reader is not db_session
            assert_governed(reader)
    assert len(opened) == 1


def test_identity_filter_cannot_disclose_a_protected_identity_value(
    db_session: Session, project: Project
) -> None:
    person = _entity(
        db_session, project, "Identity protected", _tabular={"identity": {"staff_id": "P-42"}}
    )
    defined = define_dimension(db_session, project, "identity", ["hr"])
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            person.id,
            uuid.uuid4(),
            {
                "_tabular": AccessRequirements(
                    frozenset(
                        {ScopeRequirement(defined.dimension, frozenset({defined.keys["hr"]}))}
                    )
                )
            },
        )
    config = {"identity_filter": {"field": "staff_id", "value": "P-42"}}
    assert _ids(_export(db_session, project, config)) == set()
    grant_principal(db_session, defined, _actor(project), "hr")
    assert _ids(_export(db_session, project, config)) == {str(person.id)}
