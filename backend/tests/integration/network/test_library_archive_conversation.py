"""Complete conversation export under the actual runtime role and domain gates."""

import io
import json
import uuid
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
    Message,
)
from backend.modules.assets import AssetKind, model_for
from backend.modules.library.transfers.archive_conversation import export_conversation
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


@pytest.fixture
def archive_actor(project, admin_user):
    actor = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
        tenant_id=admin_user.tenant_id,
    )
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", actor.user_id)),
    ):
        yield actor


def _archive(session, project, source, actor, checkpoint=lambda: None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        writer = ArchiveWriter(archive, checkpoint)
        receipt = export_conversation(session, project.id, source.id, actor, "conversation", writer)
    with zipfile.ZipFile(output) as archive:
        content = {name: json.loads(archive.read(name)) for name in archive.namelist()}
    return content, receipt, writer.members


def _conversation(session, project, user):
    row = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=user.id,
        title="Complete transcript",
    )
    session.add(row)
    session.flush()
    return row


def test_complete_messages_preserve_large_tool_results_without_replay_state(
    db_session, project, admin_user, archive_actor
):
    source = _conversation(db_session, project, admin_user)
    complete = "完整 original tool output\n" * 40000
    rows = [
        Message(
            conversation_id=source.id,
            tenant_id=project.tenant_id,
            role="assistant",
            content=f"Message {number}: " + complete if number == 125 else f"Message {number}",
            metadata_json={
                "research_events": [{"type": "tool_result", "result": complete}],
                "full_messages": [{"role": "system", "content": "private replay"}],
                "model_session_state": {"opaque": "private state"},
            }
            if number == 125
            else {},
        )
        for number in range(205)
    ]
    db_session.add_all(rows)
    db_session.flush()
    expected_ids = {str(row.id) for row in rows}
    content, receipt, members = _archive(db_session, project, source, archive_actor)
    messages = content["conversation/messages.json"]
    assert len(messages) == 205
    assert {message["id"] for message in messages} == expected_ids
    original = next(
        message for message in messages if message["content"].startswith("Message 125:")
    )
    assert original["content"] == "Message 125: " + complete
    assert original["metadata"]["research_events"][0]["result"] == complete
    assert original["metadata"]["full_messages_omitted"] is True
    assert original["metadata"]["model_session_state_omitted"] is True
    assert "full_messages" not in original["metadata"]
    assert "model_session_state" not in original["metadata"]
    assert receipt["references"] == [{"type": "conversation", "id": str(source.id)}]
    assert content["conversation/goals.json"] == []
    assert content["conversation/tabs.json"] == []
    assert len(members) == 4
    assert all(member["bytes"] > 0 and len(member["sha256"]) == 64 for member in members)


def test_other_users_conversation_is_refused_before_archive_members(
    db_session, project, normal_user, archive_actor
):
    source = _conversation(db_session, project, normal_user)
    with pytest.raises(HTTPException) as refused:
        _archive(db_session, project, source, archive_actor)
    assert refused.value.status_code == 404


def test_cancel_interrupts_the_stream_before_a_successful_receipt(
    db_session, project, admin_user, archive_actor
):
    source = _conversation(db_session, project, admin_user)
    db_session.add_all(
        [
            Message(
                conversation_id=source.id,
                tenant_id=project.tenant_id,
                role="user",
                content="Persisted message" * 100,
            )
            for _ in range(205)
        ]
    )
    db_session.flush()
    calls = 0

    class Cancelled(Exception):
        pass

    def cancel():
        nonlocal calls
        calls += 1
        if calls == 103:
            raise Cancelled

    with pytest.raises(Cancelled):
        _archive(db_session, project, source, archive_actor, cancel)
    assert calls == 103


def test_final_admission_rejects_owner_change_during_stream(
    db_session, project, admin_user, normal_user, archive_actor
):
    source = _conversation(db_session, project, admin_user)
    changed = False

    def change_owner():
        nonlocal changed
        if not changed:
            changed = True
            source.user_id = normal_user.id
            db_session.add(source)
            db_session.flush()

    with pytest.raises(HTTPException) as refused:
        _archive(db_session, project, source, archive_actor, change_owner)
    assert refused.value.status_code == 404


def test_closed_tabs_all_goal_history_and_original_plan_are_complete(
    db_session, project, admin_user, archive_actor
):
    source = _conversation(db_session, project, admin_user)
    source.agent_plan_state = {"steps": [{"text": "Full plan " * 1000}]}
    workspace = model_for(AssetKind.APP_WORKSPACE)(
        name="Referenced application", project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.add(workspace)
    db_session.flush()
    tab = ConversationWorkspaceTab(
        conversation_id=source.id,
        position=0,
        workspace_kind="app",
        workspace_id=workspace.id,
        closed_at=source.created_at,
    )
    db_session.add(tab)
    goals = [
        ConversationAgentGoal(
            conversation_id=source.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=admin_user.id,
            objective="Complete original objective " * 100,
            status=status,
            produced_artifacts=[{"id": str(workspace.id), "description": "Full " * 5000}],
            wait_started_at=source.created_at,
            blocker_signature="a" * 64,
            blocker_last_turn_key="original completed turn",
        )
        for status in ("complete", "active")
    ]
    db_session.add_all(goals)
    db_session.flush()
    expected_plan = source.agent_plan_state
    expected_goal_ids = {str(goal.id) for goal in goals}
    content, _, _ = _archive(db_session, project, source, archive_actor)
    assert content["conversation/conversation.json"]["agent_plan_state"] == expected_plan
    assert len(content["conversation/tabs.json"]) == 1
    exported_tab = content["conversation/tabs.json"][0]
    assert exported_tab["workspace_id"] == str(workspace.id)
    assert exported_tab["closed_at"] is not None
    exported_goals = content["conversation/goals.json"]
    assert {goal["id"] for goal in exported_goals} == expected_goal_ids
    assert all(
        goal["produced_artifacts"][0]["description"] == "Full " * 5000 for goal in exported_goals
    )
    assert all(goal["wait_started_at"] is not None for goal in exported_goals)
    assert all(goal["blocker_signature"] == "a" * 64 for goal in exported_goals)
    assert all(
        goal["blocker_last_turn_key"] == "original completed turn" for goal in exported_goals
    )


def test_export_rule_and_midstream_revocation_use_current_runtime_evidence(
    engine, owner_engine, access_fixture
):
    from backend.modules.permissions.data_access.rule_store import create_rule, delete_rule
    from backend.modules.permissions.data_access.rules import ClassificationRule, RecordSelector
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.tests.integration.access.test_access_rules_engine import _actor, _run

    f = access_fixture
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="archive-reader@example.test",
        display_name="Archive reader",
        tenant_id=f.tenant,
    )
    with Session(owner_engine) as session:
        source = Conversation(
            project_id=f.project,
            tenant_id=f.tenant,
            user_id=uuid.UUID(f.principal.principal_id),
            title="Export-protected transcript",
        )
        session.add(source)
        session.flush()
        identity = source.id
        session.execute(
            text(
                "INSERT INTO access_key_authorities(project_id,tenant_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_assign,may_grant,may_remove) "
                "SELECT :p,:t,dimension_id,id,'user',:u,true,true,true "
                "FROM access_keys WHERE id=:k ON CONFLICT DO NOTHING"
            ),
            {"p": f.project, "t": f.tenant, "u": f.principal.principal_id, "k": f.marking},
        )
        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Conversation export",
            rule=ClassificationRule(
                selector=RecordSelector(asset_kinds=frozenset({AssetKind.CONVERSATION})),
                markings=frozenset({f.marking}),
                operations=frozenset({"export"}),
            ),
        )
        grant_source = rule.id
        session.commit()
    _run(owner_engine)
    project, source = SimpleNamespace(id=f.project), SimpleNamespace(id=identity)

    def grants(enabled):
        with Session(owner_engine) as session:
            replace_principal_grants(
                session,
                f.project,
                f.principal,
                source_kind="direct",
                source_id=grant_source,
                key_ids=[f.marking] if enabled else [],
            )
            session.commit()

    try:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert session.get(Conversation, identity) is not None
            with pytest.raises(HTTPException) as refused:
                _archive(session, project, source, actor)
            assert refused.value.status_code == 403
        grants(True)
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            _, receipt, _ = _archive(session, project, source, actor)
            assert receipt["tuple_ids"]
        revoked = False

        def revoke():
            nonlocal revoked
            if not revoked:
                revoked = True
                grants(False)

        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            with pytest.raises(HTTPException) as refused:
                _archive(session, project, source, actor, revoke)
            assert refused.value.status_code == 403
        assert revoked
    finally:
        with Session(owner_engine) as session:
            delete_rule(session, f.project, _actor(f), grant_source)
            session.commit()
        _run(owner_engine)
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            owner_engine.begin() as connection,
        ):
            connection.execute(text("DELETE FROM conversations WHERE id=:id"), {"id": identity})
