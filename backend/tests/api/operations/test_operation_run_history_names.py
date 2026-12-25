# ruff: noqa: F811 - ``world`` is the shared fixture imported below.
"""Run history names the people who acted, inside the run's own tenant.

A run's events carry ``actor_display_name`` beside ``actor_user_id``, read in
one batched, tenant-scoped query however many events the run has, so history
names a person rather than an id (or the app they acted through).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sa_event
from sqlmodel import Session

from backend.api.ontology.operations_context import _run_reads_with_context
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.tests.api.operations.test_operation_output_review import (  # noqa: F401 - fixture
    RUNS,
    _auth,
    _launch,
    _operation,
    world,
)
from backend.tests.conftest import _create_user

pytestmark = pytest.mark.integration

#: Users reads a run-events request makes, however many events the run has: the
#: caller, then the run's people and the events' actors together.
USER_READS_PER_EVENTS_REQUEST = 2


def test_run_history_names_each_actor_inside_the_tenant_in_one_query(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    provisioned_tenant,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, _target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )
    stranger = _create_user(db_session, email="stranger@elsewhere.test")
    stranger.tenant_id = provisioned_tenant.id
    db_session.add(stranger)
    for actor in (stranger.id, None, *[world["proposer"].id] * 5):
        db_session.add(
            OntologyOperationEvent(
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                operation_run_id=run.id,
                kind="edited",
                actor_user_id=actor,
                payload={},
            )
        )
    db_session.commit()

    user_reads: list[str] = []

    def count_user_reads(_conn, _cursor, statement, *_args):
        if "FROM users" in statement:
            user_reads.append(statement)

    engine = db_session.get_bind()
    sa_event.listen(engine, "before_cursor_execute", count_user_reads)
    try:
        response = client.get(f"{RUNS}/{run.id}/events", headers=_auth(world["reviewer"]))
    finally:
        sa_event.remove(engine, "before_cursor_execute", count_user_reads)
    assert response.status_code == 200, response.text
    expected = {
        str(world["proposer"].id): "proposer",
        str(world["launcher"].id): "launcher",
        str(stranger.id): None,
        None: None,
    }
    rows = response.json()
    assert {row["actor_user_id"] for row in rows} == set(expected)
    for row in rows:
        assert row["actor_display_name"] == expected[row["actor_user_id"]], row
    assert len(user_reads) == USER_READS_PER_EVENTS_REQUEST, user_reads

    # The run itself names who ran it.
    read = client.get(f"{RUNS}/{run.id}", headers=_auth(world["reviewer"]))
    assert read.status_code == 200, read.text
    assert read.json()["executed_by_display_name"] == "launcher"
    assert read.json()["proposed_by_display_name"] == "proposer"


def test_a_blank_name_reads_the_same_in_run_reads_events_and_bindings(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    provisioned_tenant,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, _target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )
    launcher = db_session.get(User, world["launcher"].id)
    launcher.display_name = "   "
    db_session.add(launcher)
    db_session.commit()
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, run.id)
    email = launcher.email

    def run_read(role: str):
        return _run_reads_with_context(
            db_session, [run], caller_capabilities=frozenset(BUILTIN_ROLE_CAPABILITIES[role])
        )[0]

    # A reviewer sees the email of a person with no name; a reader sees nothing.
    assert run_read("editor").executed_by_display_name == email
    assert run_read("viewer").executed_by_display_name is None

    events = client.get(f"{RUNS}/{run.id}/events", headers=_auth(world["reviewer"]))
    assert events.status_code == 200, events.text
    launched = [row for row in events.json() if row["actor_user_id"] == str(launcher.id)]
    assert launched and {row["actor_display_name"] for row in launched} == {email}

    # An effect never writes an email: the name binding renders nothing.
    context = _EffectContext(target=_target, session=db_session)
    assert context.run_user_name(run, "executed_by") is None
    assert context.run_user_name(run, "proposed_by") == "proposer"
