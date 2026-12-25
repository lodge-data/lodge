"""A relationship action can select records from its declared owning project."""

import pytest
from sqlmodel import select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.assets.edges import AssetEdge
from backend.modules.ontology.operations.endpoint_disclosure import unreadable_endpoint_runs
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.tests.support.cross_project_world import add_project, add_type
from backend.tests.unit.operations.test_operation_effect_fan_out import (
    _entity,
    _execute,
    _links,
    _operation,
    _types,
)


@pytest.mark.parametrize("multi", [True, False])
def test_foreign_action_links_only_declared_records_and_reuses_links(
    db_session, project, admin_user, normal_user, multi
):
    _types(db_session, project)
    directory = add_project(db_session, admin_user.id, "Directory")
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
    wrong = _entity(db_session, project, "person", "Other contact")
    ref = "param_all:contacts" if multi else "param:contacts"
    spec = {"type": "array", "items": {"type": "string"}} if multi else {"type": "string"}
    action = _operation(
        db_session,
        project,
        admin_user,
        target="escalation",
        effects=[
            {
                "kind": "create_relationship",
                "from_ref": "target",
                "to_ref": ref,
                "relationship_type": "includes_person",
            }
        ],
        parameters={"contacts": spec},
    )
    for _ in range(2):
        run = _execute(
            db_session,
            action,
            note,
            admin_user,
            {"contacts": [str(coach.id)] if multi else str(coach.id)},
        )
        assert run.status == "succeeded"
        lineage = db_session.exec(select(AssetEdge).where(AssetEdge.upstream_id == run.id)).one()
        assert lineage.downstream_kind == "relationship"
        with principal_scope(AccessPrincipal("user", str(admin_user.id))):
            assert unreadable_endpoint_runs(db_session, [run]) == set()
        with principal_scope(AccessPrincipal("user", str(normal_user.id))):
            assert unreadable_endpoint_runs(db_session, [run]) == {run.id}
    assert _links(db_session, "includes_person") == {(note.id, coach.id)}
    with pytest.raises(OperationValidationError, match="unavailable"):
        _execute(
            db_session,
            action,
            note,
            admin_user,
            {"contacts": [str(coach.id), str(wrong.id)] if multi else str(wrong.id)},
        )
    assert _links(db_session, "includes_person") == {(note.id, coach.id)}
