"""Through the API, who acted decides whether an operation replaces a hand edit.

A signed-in person's run does. A program's run does not, even one that acts
under the same person's name and calls itself a user. The answer is the same
for a caller who may not read the whole record, and on a branch.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.core.authz.builtin_roles import PROJECT_SCOPED_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.entity_ledger.fold import fold_action_writeback, fold_user_overrides
from backend.modules.ontology.entity_ledger.store import load_ledger_rows
from backend.modules.ontology.operations import create_operation_type, execute_operation_run
from backend.tests.api.branches.test_branch_entity_profile_writes import _api_key_headers, _branch
from backend.tests.api.apps.test_current_profile_edit import _protect_property
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.support.database_roles import owner_role


def _operation(db_session, project, admin_user, *, approval=False, linked=False):
    """Edit ``note`` on the target, or on the record the run's ``record`` names."""
    where = (
        {"kind": "update_entity", "entity_ref": "param:record"}
        if linked
        else {"kind": "update_target_properties"}
    )
    operation = create_operation_type(
        db_session,
        project=project,
        name=f"edit_{uuid.uuid4().hex[:8]}",
        display_name="Edit record",
        target_entity_type="record",
        parameter_schema={
            "type": "object",
            "properties": {"note": {"type": "string"}, "record": {"type": "string"}},
        },
        approval_policy={"requires_approval": approval, "allow_auto_execute": not approval},
        effect_schema={
            "version": 1,
            "effects": [{**where, "properties": {"note": {"parameter": "note"}}}],
        },
        actor_id=admin_user.id,
    )
    db_session.commit()
    return operation


def _hand_edit(client, target, note, headers=None):
    edited = client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"note": note}, "corrects": ["note"]},
        headers=headers or {},
    )
    assert edited.status_code == 200, edited.text


def _propose(client, operation, target, note, *, headers=None, record=None, **body):
    response = client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": str(operation.id),
            "target_entity_id": str(target.id),
            "parameters": {"note": note, **({"record": str(record.id)} if record else {})},
            **body,
        },
        headers=headers or {},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _stored(db_session, entity_id):
    """The record's note, its human layer and the ledger rows behind both layers."""
    with owner_role(db_session):
        db_session.expire_all()
        entity = db_session.get(Entity, entity_id)
        overrides, actions = db_session.execute(
            text("SELECT user_overrides,action_writeback FROM entity_profiles WHERE entity_id=:e"),
            {"e": entity_id},
        ).one()
        rows = load_ledger_rows(db_session, [entity])[entity_id]
        assert fold_user_overrides(rows) == overrides
        assert fold_action_writeback(rows) == actions
        human = next(
            row.payload
            for row in rows
            if row.source_asset_kind == "human_edit" and row.contribution_key == "property:note"
        )
        return entity.properties["note"], overrides, human


def test_a_signed_in_persons_run_replaces_the_hand_edit(
    admin_client, db_session, project, admin_user
):
    target = _target(db_session, project)
    _hand_edit(admin_client, target, "By hand")
    operation = _operation(db_session, project, admin_user)

    run = _propose(admin_client, operation, target, "From the app", execute=True)

    assert run["status"] == "succeeded", run
    note, overrides, human = _stored(db_session, target.id)
    assert note == overrides["properties"]["note"] == human["value"] == "From the app"
    assert human["replaced"]["value"] == "By hand"


def test_a_programs_run_leaves_the_hand_edit(admin_client, db_session, project, admin_user):
    target = _target(db_session, project)
    _hand_edit(admin_client, target, "By hand")
    operation = _operation(db_session, project, admin_user)

    run = _propose(
        admin_client,
        operation,
        target,
        "From a script",
        headers=_api_key_headers(db_session, admin_user, project),
        execute=True,
        proposed_by_kind="user",
    )

    assert run["status"] == "succeeded", run
    note, overrides, human = _stored(db_session, target.id)
    assert note == overrides["properties"]["note"] == human["value"] == "By hand"
    [kept] = run["result"]["not_applied"]
    assert (kept["property"], kept["reason"]) == ("note", "hand_edit")


def test_the_value_history_shows_what_each_run_did_to_a_hand_edit(
    admin_client, db_session, project, admin_user
):
    target = _target(db_session, project)
    operation = _operation(db_session, project, admin_user)
    script = _api_key_headers(db_session, admin_user, project)
    _hand_edit(admin_client, target, "By hand")
    _propose(admin_client, operation, target, "From the app", execute=True)
    _propose(admin_client, operation, target, "From a script", headers=script, execute=True)

    history = admin_client.get(
        f"/api/ontology/entities/{target.id}/history", params={"property_name": "note"}
    )

    assert history.status_code == 200, history.text
    kept_out, replacing = [e for e in history.json()["events"] if e["kind"] == "operation"]
    assert (replacing["value"], replacing["previous_value"]) == ("From the app", "By hand")
    assert replacing["note"] is None
    # The script's value never held, so it is not listed as one.
    assert kept_out["value_known"] is False
    assert "was not changed" in kept_out["note"]
    assert history.json()["current"]["value"] == "From the app"


@pytest.fixture
def hidden_record(admin_client, db_session, project):
    """A hand-edited record that holds another value its editor may not read."""
    record = _target(db_session, project, "Hidden record")
    _hand_edit(admin_client, record, "By hand")
    _protect_property(db_session, project, record)
    return record


def test_a_persons_run_replaces_a_hand_edit_it_may_not_read(
    admin_client, db_session, project, admin_user, hidden_record
):
    operation = _operation(db_session, project, admin_user, linked=True)

    run = _propose(
        admin_client,
        operation,
        _target(db_session, project),
        "From the app",
        record=hidden_record,
        execute=True,
    )

    assert run["status"] == "succeeded", run
    note, overrides, human = _stored(db_session, hidden_record.id)
    assert note == overrides["properties"]["note"] == human["value"] == "From the app"
    assert overrides["updated_by"] == human["actor_id"] == str(admin_user.id)
    assert human["operation_run_id"] == run["id"]
    assert human["replaced"]["value"] == "By hand"
    assert human["replaced"]["actor_id"] == str(admin_user.id)
    assert "By hand" not in str(run)
    [replaced] = run["result"]["replaced_hand_edits"]
    assert (replaced["property"], replaced["edited_by"]) == ("note", None)


def test_a_programs_run_leaves_a_hand_edit_it_may_not_read(
    admin_client, db_session, project, admin_user, hidden_record
):
    operation = _operation(db_session, project, admin_user, linked=True)

    run = _propose(
        admin_client,
        operation,
        _target(db_session, project),
        "From a script",
        headers=_api_key_headers(db_session, admin_user, project),
        record=hidden_record,
        execute=True,
    )

    assert run["status"] == "succeeded", run
    note, overrides, human = _stored(db_session, hidden_record.id)
    assert note == overrides["properties"]["note"] == human["value"] == "By hand"
    [kept] = run["result"]["not_applied"]
    assert (kept["property"], kept["reason"]) == ("note", "hand_edit")


def test_a_hand_edit_made_after_the_decision_stands_unread(
    admin_client, db_session, project, admin_user, hidden_record
):
    operation = _operation(db_session, project, admin_user, approval=True, linked=True)
    run = _propose(
        admin_client, operation, _target(db_session, project), "Proposed", record=hidden_record
    )
    approved = admin_client.post(f"/api/ontology/operation-runs/{run['id']}/approve")
    assert approved.status_code == 200, approved.text
    _hand_edit(admin_client, hidden_record, "Later")

    # A worker executes it, so the person's word is the approval.
    execute_operation_run(
        db_session,
        run=db_session.get(OntologyOperationRun, uuid.UUID(run["id"])),
        actor_id=admin_user.id,
        caller_capabilities=PROJECT_SCOPED_CAPABILITIES,
    )
    db_session.commit()

    assert _stored(db_session, hidden_record.id)[0] == "Later"


def test_a_persons_approval_of_an_agents_proposal_replaces_the_hand_edit(
    admin_client, db_session, project, admin_user
):
    target = _target(db_session, project)
    _hand_edit(admin_client, target, "By hand")
    operation = _operation(db_session, project, admin_user, approval=True)
    run = _propose(admin_client, operation, target, "Suggested", proposed_by_kind="agent")

    for action in ("approve", "execute"):
        response = admin_client.post(f"/api/ontology/operation-runs/{run['id']}/{action}")
        assert response.status_code == 200, response.text

    assert _stored(db_session, target.id)[0] == "Suggested"


def test_a_run_on_a_branch_leaves_mains_hand_edit(admin_client, db_session, project, admin_user):
    target = _target(db_session, project)
    _hand_edit(admin_client, target, "By hand")
    operation = _operation(db_session, project, admin_user)
    branch = _branch(db_session, project)

    run = _propose(
        admin_client,
        operation,
        target,
        "On the branch",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
        execute=True,
    )

    assert run["status"] == "succeeded", run
    note, _, human = _stored(db_session, target.id)
    assert note == human["value"] == "By hand"
    assert "replaced" not in human
    with project_branch_scope(branch.id):
        copy = db_session.exec(
            select(Entity).where(
                Entity.project_branch_id == branch.id, Entity.entity_type == "record"
            )
        ).one()
        assert copy.properties["note"] == "On the branch"
