"""Operation run payloads follow the current viewer's canonical record requirements."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.api.ontology.operations_context import _run_reads_with_context
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.run_edits import update_operation_run_target_properties
from backend.modules.permissions.data_access.operation_gate import FieldWriteRefused
from backend.tests.integration.access.test_operation_runs_access import (
    _as,
    _protect_property,
    _runs_world,
)
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import grant_principal, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _indexed_result(entity_ids: list[str], relationship_ids: list[str]) -> dict:
    return {
        "graph_snapshot_sha256": "a" * 64,
        "graph_snapshot_index": {
            "schema_version": 1,
            "root_entity_id": entity_ids[0],
            "entity_ids": entity_ids,
            "relationship_ids": relationship_ids,
            "traversal": {"direction": "both", "max_hops": 1},
            "timeseries_sources": [],
        },
    }


def _read(session: Session, run):
    return _run_reads_with_context(
        session, [run], caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"]
    )[0]


def test_protected_values_are_absent_readonly_and_cannot_be_submitted(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, keys = _runs_world(db_session, project, admin_user)
    run = runs["open"]
    target = db_session.get(Entity, run.target_entity_id)
    _protect_property(db_session, keys, target, "subject", "staff")
    run.result, run.error = {"echo": "Subject Open"}, "Invalid value Subject Open"
    db_session.flush()
    with _as(project, member) as principal:
        read = _read(db_session, run)
        fields = {field.name: field for field in read.editable_fields.target_properties}
        assert fields["subject"].value is None and fields["subject"].readonly
        assert fields["body"].value == "Body" and not fields["body"].readonly
        assert "Subject Open" not in repr(read)
        assert read.result == {} and read.error
        assert read.parameters_withheld
        with pytest.raises(FieldWriteRefused):
            update_operation_run_target_properties(
                db_session,
                run=run,
                properties={"subject": "forged"},
                actor_id=member.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
            )
        update_operation_run_target_properties(
            db_session,
            run=run,
            properties={"body": "Corrected"},
            actor_id=member.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        grant_principal(db_session, keys, principal, "staff")
        cleared = _read(db_session, run)
        assert "Subject Open" in repr(cleared)
        fields = {field.name: field for field in cleared.editable_fields.target_properties}
        assert fields["body"].value == "Corrected"


def test_hidden_target_discloses_neither_name_nor_editable_values(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, _ = _runs_world(db_session, project, admin_user)
    run = runs["staff"]
    with _as(project, member):
        read = _read(db_session, run)
        assert "Staff only" not in repr(read)
        assert read.target_entity_name is None
        assert read.editable_fields is None


def test_graph_index_is_withheld_until_every_dependency_is_readable(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, keys = _runs_world(db_session, project, admin_user)
    run = runs["open"]
    dependency = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parameter",
        canonical_name="Wheel load",
        properties={"value": 4200},
    )
    db_session.add(dependency)
    db_session.flush()
    dependency_id = dependency.id
    _protect_property(db_session, keys, dependency, "value", "staff")
    run.result = _indexed_result([str(run.target_entity_id), str(dependency_id)], [])
    db_session.flush()
    with _as(project, member) as principal:
        assert _read(db_session, run).result == {}
        grant_principal(db_session, keys, principal, "staff")
        assert _read(db_session, run).result["graph_snapshot_index"]["entity_ids"] == [
            str(run.target_entity_id),
            str(dependency_id),
        ]


def test_unknown_indexed_relationship_withholds_the_whole_snapshot(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, _ = _runs_world(db_session, project, admin_user)
    run = runs["open"]
    run.result = _indexed_result([str(run.target_entity_id)], [str(uuid.uuid4())])
    db_session.flush()
    with _as(project, member):
        assert _read(db_session, run).result == {}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.pop("graph_snapshot_index"),
        lambda value: value.update(graph_snapshot_index="invalid"),
        lambda value: value["graph_snapshot_index"].update(entity_ids="invalid"),
        lambda value: value["graph_snapshot_index"].update(entity_ids=["invalid"]),
        lambda value: value["graph_snapshot_index"].update(entity_ids=[7]),
        lambda value: value["graph_snapshot_index"].pop("relationship_ids"),
    ],
)
def test_malformed_input_index_fails_closed(
    db_session: Session, project: Project, admin_user: User, member: User, mutate
) -> None:
    _, runs, _ = _runs_world(db_session, project, admin_user)
    run = runs["open"]
    result = _indexed_result([str(run.target_entity_id)], [])
    mutate(result)
    run.result = {**result, "echo": "Private input"}
    db_session.flush()
    with _as(project, member):
        assert _read(db_session, run).result == {}


def test_verification_payload_is_withheld_for_a_hidden_bound_subject(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _, runs, keys = _runs_world(db_session, project, admin_user)
    run = runs["open"]
    hazard = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="hazard",
        canonical_name="Restricted rollover",
        properties={},
    )
    db_session.add(hazard)
    db_session.flush()
    hazard_id = hazard.id
    restrict_entity(db_session, keys, hazard_id, "staff")
    run.result = {
        "resource_task": {
            "external_task": {
                "verification_assessment": {
                    "schema": "lodge.engineering-verification-assessment.v1",
                    "status": "passed",
                    "basis": {"site_model_id": str(uuid.uuid4())},
                    "criteria": [
                        {
                            "criterion_id": "rollover",
                            "requirement": {"entity_id": str(run.target_entity_id)},
                            "hazards": [{"entity_id": str(hazard_id)}],
                            "evidence": None,
                        }
                    ],
                }
            }
        }
    }
    db_session.flush()
    with _as(project, member) as principal:
        assert _read(db_session, run).result == {}
        grant_principal(db_session, keys, principal, "staff")
        external = _read(db_session, run).result["resource_task"]["external_task"]
        assert external["verification_assessment"]["status"] == "passed"
        assert external["verification_refresh"]["status"] == "refresh_required"
