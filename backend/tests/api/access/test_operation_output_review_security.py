# ruff: noqa: F811 - ``world`` is the shared fixture imported below.
"""Who may decide or change an agent's output held for review, and when.

Approving held output writes whatever the run holds at that moment, so the
edit paths are part of the decision, the approval names the version of the
values its reviewer read, execution is re-checked at approval, concurrent
decisions are serialised on the row, and neither an agent nor app code can
decide or edit it. Run reads withhold values the caller cannot see and name
people only within the run's tenant.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology.operations_context import _run_reads_with_context
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import cancel_operation_run
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
)
from backend.tests.api.operations.test_operation_output_review import (  # noqa: F401 - fixture
    RUNS,
    _approve,
    _auth,
    _launch,
    _operation,
    _outcomes,
    _reload,
    _version,
    world,
)
from backend.tests.conftest import _create_user
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.support.guest_access import define_dimension, grant_principal
from backend.tests.support.tenants import add_tenant

pytestmark = pytest.mark.integration

_APP = {"X-Lodge-App-Workspace-Id": "00000000-0000-4000-8000-000000000077"}


def _held(db_session, project, admin_user, world, monkeypatch, **policy: Any):
    operation = _operation(db_session, project, admin_user, review_agent_output=True, **policy)
    return _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )


def _unwritten(db_session: Session, target: Entity) -> bool:
    return _reload(db_session, Entity, target.id).properties == {"vendor_name": "Unknown"}


def test_only_an_eligible_reviewer_may_edit_held_output(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    run, target = _held(
        db_session, project, admin_user, world, monkeypatch, allow_self_approval=False
    )

    # Proposer grade is enough to edit a proposal, not an agent's held output.
    for user in (world["limited"], world["launcher"]):
        for edit, body in (
            ("parameters", {"parameters": {"total": 1}}),
            ("target-properties", {"properties": {"vendor_name": "Forged"}}),
        ):
            refused = client.patch(f"{RUNS}/{run.id}/{edit}", headers=_auth(user), json=body)
            assert refused.status_code == 403, refused.text
    held = _reload(db_session, OntologyOperationRun, run.id)
    assert held.parameters["total"] == 184.72
    assert _unwritten(db_session, target)

    edited = client.patch(
        f"{RUNS}/{run.id}/parameters",
        headers=_auth(world["reviewer"]),
        json={"parameters": {"total": 18.47}},
    )
    assert edited.status_code == 200, edited.text


def test_approval_names_the_version_it_reviewed(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    run, target = _held(db_session, project, admin_user, world, monkeypatch)
    seen = _version(client, world["reviewer"], project, run.id)
    assert seen

    missing = client.post(f"{RUNS}/{run.id}/approve", headers=_auth(world["reviewer"]))
    assert missing.status_code == 409, missing.text
    assert "review_version" in missing.json()["detail"]

    # Someone else changes the values after this reviewer read them.
    client.patch(
        f"{RUNS}/{run.id}/parameters",
        headers=_auth(world["owner"]),
        json={"parameters": {"total": 999}},
    ).raise_for_status()
    stale = _approve(client, world["reviewer"], project, run.id, version=seen)
    assert stale.status_code == 409, stale.text
    assert "changed after you reviewed it" in stale.json()["detail"]
    assert _reload(db_session, OntologyOperationRun, run.id).status == "pending_output_review"

    approved = _approve(client, world["reviewer"], project, run.id)
    assert approved.status_code == 200, approved.text
    assert _reload(db_session, Entity, target.id).properties["total"] == 999


def test_a_target_property_edit_moves_the_review_version(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    """The edit lives on the target, not the run, and must still invalidate a review."""
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    operation.effect_schema = {
        "version": 1,
        "effects": [
            {
                "kind": "update_target_properties",
                "properties": {
                    "total": {"parameter": "total"},
                    "vendor_name": {"target_property": "vendor_name"},
                },
            }
        ],
    }
    db_session.add(operation)
    db_session.commit()
    run, _target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
        report={"total": 5},
    )
    seen = _version(client, world["reviewer"], project, run.id)

    edited = client.patch(
        f"{RUNS}/{run.id}/target-properties",
        headers=_auth(world["owner"]),
        json={"properties": {"vendor_name": "Edited"}},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["review_version"] != seen

    stale = _approve(client, world["reviewer"], project, run.id, version=seen)
    assert stale.status_code == 409, stale.text
    assert _reload(db_session, OntologyOperationRun, run.id).status == "pending_output_review"


def test_bulk_approval_needs_each_held_runs_version(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    run, target = _held(db_session, project, admin_user, world, monkeypatch)

    bulk = client.post(
        f"{RUNS}/bulk-review",
        headers=_auth(world["reviewer"]),
        json={"project_id": str(project.id), "run_ids": [str(run.id)], "action": "approve_execute"},
    )

    assert bulk.status_code == 200, bulk.text
    [result] = bulk.json()["results"]
    assert result["ok"] is False
    assert "review_version" in result["error"]
    assert _unwritten(db_session, target)


def test_app_code_cannot_decide_or_edit_held_output(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    run, target = _held(
        db_session,
        project,
        admin_user,
        world,
        monkeypatch,
        review_decisions=["approve", "reject", "request_revision"],
    )

    approve = _approve(client, world["reviewer"], project, run.id, headers=_APP)
    assert approve.status_code == 403, approve.text
    assert "app code" in approve.json()["detail"]
    for action in ("cancel", "request-revision"):
        refused = client.post(
            f"{RUNS}/{run.id}/{action}", headers={**_auth(world["reviewer"]), **_APP}
        )
        assert refused.status_code == 403, refused.text
    for edit, body in (
        ("parameters", {"parameters": {"total": 1}}),
        ("target-properties", {"properties": {"vendor_name": "Forged"}}),
    ):
        refused = client.patch(
            f"{RUNS}/{run.id}/{edit}", headers={**_auth(world["reviewer"]), **_APP}, json=body
        )
        assert refused.status_code == 403, refused.text
    assert _reload(db_session, OntologyOperationRun, run.id).status == "pending_output_review"
    assert _unwritten(db_session, target)


def test_app_code_still_decides_ordinary_proposals(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    operation = _operation(
        db_session,
        project,
        admin_user,
        name="plain_read",
        requires_approval=True,
        allow_auto_execute=False,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="receipt",
        canonical_name="Receipt proposal",
        properties={},
    )
    db_session.add(target)
    db_session.commit()
    created = client.post(
        RUNS,
        headers=_auth(world["proposer"]),
        json={"operation_type_id": str(operation.id), "target_entity_id": str(target.id)},
    )
    assert created.status_code == 201, created.text

    approved = client.post(
        f"{RUNS}/{created.json()['id']}/approve", headers={**_auth(world["reviewer"]), **_APP}
    )

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


def test_approving_held_output_needs_execute_authority(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    run, target = _held(db_session, project, admin_user, world, monkeypatch)

    refused = _approve(client, world["no_execute"], project, run.id)

    assert refused.status_code == 403, refused.text
    assert "operation.run.execute" in refused.json()["detail"]
    assert _unwritten(db_session, target)


@pytest.mark.parametrize(
    "change", ["archived", "cancel_requested", "state", "schema", "target_type"]
)
def test_execution_is_rechecked_at_approval(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
    change: str,
) -> None:
    operation = _operation(
        db_session,
        project,
        admin_user,
        review_agent_output=True,
    )
    operation.allowed_source_states = ["received"]
    db_session.add(operation)
    db_session.commit()
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )
    version = _version(client, world["reviewer"], project, run.id)
    held = _reload(db_session, OntologyOperationRun, run.id)
    if change == "archived":
        operation.status = "archived"
        db_session.add(operation)
    elif change == "cancel_requested":
        from datetime import datetime, timezone

        held.cancel_requested_at = datetime.now(timezone.utc)
        db_session.add(held)
    elif change == "state":
        state = ensure_object_state(db_session, target, actor_kind="system", actor_id=None)
        record_state_transition(
            db_session,
            object_state=state,
            entity=target,
            to_state="needs_revision",
            actor_kind="system",
            actor_id=None,
        )
    elif change == "target_type":
        # The target was retyped to something this operation does not act on.
        target = _reload(db_session, Entity, target.id)
        target.entity_type = "receipt_archive"
        db_session.add(target)
    else:
        # A value the schema refuses, written around the edit route.
        held.parameters = {**held.parameters, "total": "a lot"}
        db_session.add(held)
    db_session.commit()
    if change in {"cancel_requested", "schema"}:
        version = _version(client, world["reviewer"], project, run.id)

    refused = _approve(client, world["reviewer"], project, run.id, version=version)

    assert refused.status_code in {403, 409}, refused.text
    assert _reload(db_session, OntologyOperationRun, run.id).status == "pending_output_review"
    assert _unwritten(db_session, target)
    assert _outcomes(db_session, run.id) == []


def test_a_reject_after_an_approval_does_not_overwrite_it(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    from sqlalchemy.orm.attributes import set_committed_value

    run, _target = _held(db_session, project, admin_user, world, monkeypatch)
    assert _approve(client, world["reviewer"], project, run.id).status_code == 200
    stale = _reload(db_session, OntologyOperationRun, run.id)
    assert stale.status == "succeeded"
    # A reject that read the run before the approval landed: its copy still
    # says pending. The decision must act on the locked row, not that copy.
    set_committed_value(stale, "status", "pending_output_review")
    with pytest.raises(OperationValidationError, match="already terminal"):
        cancel_operation_run(
            db_session,
            run=stale,
            actor_id=world["owner"].id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
    db_session.rollback()

    assert _reload(db_session, OntologyOperationRun, run.id).status == "succeeded"
    assert _outcomes(db_session, run.id) == ["ontology.operation.succeeded"]


def test_the_agent_control_tool_cannot_reject_held_output(
    db_session: Session, project: Project, admin_user: User, world, monkeypatch, session_factory
) -> None:
    from backend.core.agent.ontology_operation_control_tool import (
        ControlOntologyOperationTool,
    )
    from backend.tests.unit.agent.test_ontology_operation_agent_tools import (
        _context,
        _conversation,
    )

    run, target = _held(db_session, project, admin_user, world, monkeypatch)
    tool = ControlOntologyOperationTool(session_factory, project.id, user_id=world["reviewer"].id)
    conversation = _conversation(db_session, project, world["reviewer"])
    tool.set_invocation_context(_context(conversation, tool.name(), world["reviewer"]))

    with _as(project, world["reviewer"]):
        refused = tool._execute_sync({"operation_run_id": str(run.id), "action": "cancel"})

    assert refused["ok"] is False
    assert "an agent cannot" in refused["error"]
    assert _reload(db_session, OntologyOperationRun, run.id).status == "pending_output_review"
    assert _unwritten(db_session, target)


def test_names_stay_inside_the_tenant_and_emails_need_review_authority(
    db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    run, _target = _held(db_session, project, admin_user, world, monkeypatch)
    stranger = _create_user(db_session, email="stranger@elsewhere.test")
    stranger.tenant_id = add_tenant(db_session)
    nameless = world["reviewer"]
    nameless.display_name = ""
    db_session.add_all([stranger, nameless])
    held = _reload(db_session, OntologyOperationRun, run.id)
    held.approved_by = stranger.id
    held.executed_by = stranger.id
    held.output_reviewed_by = nameless.id
    db_session.add(held)
    db_session.commit()

    def read(capabilities: frozenset[str]):
        return _run_reads_with_context(
            db_session,
            [_reload(db_session, OntologyOperationRun, run.id)],
            caller_capabilities=capabilities,
        )[0]

    reviewer_view = read(frozenset(BUILTIN_ROLE_CAPABILITIES["editor"]))
    viewer_view = read(frozenset(BUILTIN_ROLE_CAPABILITIES["viewer"]))

    assert reviewer_view.approved_by_display_name is None
    assert reviewer_view.executed_by_display_name is None
    assert reviewer_view.output_reviewed_by_display_name == "reviewer@test.local"
    assert viewer_view.output_reviewed_by_display_name is None
    assert viewer_view.proposed_by_display_name == "proposer"


def test_parameters_are_withheld_from_callers_who_cannot_read_the_target(
    db_session: Session, project: Project, admin_user: User, world, monkeypatch
) -> None:
    run, target = _held(db_session, project, admin_user, world, monkeypatch)
    target = _reload(db_session, Entity, target.id)
    keys = define_dimension(db_session, project, "review_access", ["sealed"])
    target.properties = {**target.properties, "vendor_name": "Harbor Hardware"}
    db_session.add(target)
    db_session.flush()
    _protect_property(db_session, keys, target, "vendor_name", "sealed")
    db_session.commit()

    def read(capabilities: frozenset[str]):
        return _run_reads_with_context(
            db_session,
            [_reload(db_session, OntologyOperationRun, run.id)],
            caller_capabilities=capabilities,
        )[0]

    with _as(project, world["reviewer"]):
        restricted = read(frozenset(BUILTIN_ROLE_CAPABILITIES["viewer"]))
    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "sealed")
    with _as(project, admin_user):
        admin = read(frozenset(BUILTIN_ROLE_CAPABILITIES["admin"]))

    assert "Harbor Hardware" not in repr(restricted)
    assert restricted.parameters == {"vendor_name": None, "total": None}
    assert restricted.parameters_withheld is True
    assert restricted.review_version is None
    assert admin.parameters["vendor_name"] == "Harbor Hardware"
    assert admin.review_version is not None
