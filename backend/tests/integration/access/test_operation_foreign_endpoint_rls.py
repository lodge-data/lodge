"""Changing a directory record's access also changes action writes and historical reads."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.operation_subjects import enforce_operation_run_subject
from backend.api.ontology.operations_context import _run_reads_with_context
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.operations.endpoint_disclosure import unreadable_endpoint_runs
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.tests.integration.ontology.test_cross_project_resolution_restricted import (
    _holder,
    _restrict,
)
from backend.tests.integration.ontology.test_cross_project_resolution_restricted import (
    db_session as db_session,
)
from backend.tests.support.cross_project_world import add_project, add_type
from backend.tests.unit.operations.test_operation_effect_fan_out import (
    _entity,
    _execute,
    _links,
    _operation,
    _types,
)


def test_foreign_record_revocation_blocks_a_second_action_and_withholds_history(
    db_session, owner_engine, project, admin_user
):
    _types(db_session, project)
    directory = add_project(db_session, admin_user.id, "AcmeStats")
    add_type(
        db_session,
        project,
        name="includes_person",
        from_type="escalation",
        to_type="person",
        to_project=directory,
    )
    note = _entity(db_session, project, "escalation", "Conversation")
    coach = _entity(db_session, directory, "person", "Coach")
    other = _entity(db_session, directory, "person", "Second coach")
    action = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[
            {
                "kind": "create_relationship",
                "from_ref": "target",
                "to_ref": "param_all:contacts",
                "relationship_type": "includes_person",
            }
        ],
        parameters={"contacts": {"type": "array", "items": {"type": "string"}}},
    )
    run = _execute(db_session, action, note, admin_user, {"contacts": [str(coach.id)]})
    run_id, note_id, coach_id, other_id = run.id, note.id, coach.id, other.id
    world = SimpleNamespace(hub=directory, roster={"coach": coach})
    access = _restrict(owner_engine, world, "coach")
    holder = _holder(owner_engine, world, access)
    with tenant_scope(project.tenant_id):
        with principal_scope(AccessPrincipal("user", str(holder))):
            assert unreadable_endpoint_runs(db_session, [run]) == set()
        with principal_scope(AccessPrincipal("user", str(admin_user.id))):
            assert unreadable_endpoint_runs(db_session, [run]) == {run_id}
            with pytest.raises(HTTPException) as refused:
                enforce_operation_run_subject(db_session, run=run, operation="read")
            assert refused.value.status_code == 404
            (read,) = _run_reads_with_context(db_session, [run], caller_capabilities=frozenset())
            assert read.result_withheld and read.parameters_withheld
            assert str(coach_id) not in read.model_dump_json()
            with pytest.raises(OperationValidationError, match="unavailable"):
                _execute(
                    db_session,
                    action,
                    note,
                    admin_user,
                    {"contacts": [str(other_id), str(coach_id)]},
                )
    db_session.rollback()
    with Session(owner_engine) as audit:
        assert _links(audit, "includes_person") == {(note_id, coach_id)}
