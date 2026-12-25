"""Deleting a branch must not take the operator's conversations with it.

``purge_branch_state`` excludes CONVERSATION_PLANE_TABLES on purpose: a branch
purge is not supposed to touch conversations. But the FK to ``project_branches``
carried ON DELETE CASCADE, so Postgres deleted them anyway the moment the branch
row went. The application declined to delete the transcript and the database
deleted it regardless, which is why "my conversation is gone" kept coming back
after the purge had already been taught to leave it alone.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.base import utcnow
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
    Message,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches import purge as branch_purge
from backend.modules.project_branches.purge import purge_branch_state

pytestmark = pytest.mark.integration

_CONVERSATION_PLANE = (
    "conversations",
    "messages",
    "conversation_agent_goals",
    "conversation_workspace_tabs",
)


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    return branch


def test_a_conversation_outlives_the_branch_it_was_opened_in(
    db_session: Session, project: Project, normal_user
) -> None:
    branch = _branch(db_session, project)
    with branch_scope(branch.id):
        conversation = Conversation(
            project_id=project.id,
            user_id=normal_user.id,
            title="Ontology work",
            project_branch_id=branch.id,
        )
        db_session.add(conversation)
        db_session.commit()
        db_session.add(
            Message(
                conversation_id=conversation.id,
                role="user",
                content="replace the 2020-only team source",
                project_branch_id=branch.id,
            )
        )
        db_session.commit()
    conversation_id = conversation.id

    db_session.execute(text("delete from project_branches where id = :b"), {"b": str(branch.id)})
    db_session.commit()

    survivor = db_session.get(Conversation, conversation_id)
    assert survivor is not None, "the branch delete cascaded the conversation away"
    # Returned to Main, which is where the read overlay can still find it: the
    # conversation plane is exempt from branch scoping precisely so a
    # conversation is never stranded behind a branch that no longer exists.
    assert survivor.project_branch_id is None

    messages = list(
        db_session.exec(select(Message).where(Message.conversation_id == conversation_id))
    )
    assert len(messages) == 1, "the transcript was deleted with the branch"
    assert messages[0].project_branch_id is None


def test_no_conversation_plane_table_cascades_from_a_branch(
    db_session: Session,
) -> None:
    """Stated against the live schema rather than the models.

    The cascade this fixes was inherited by a column rename in 0398, not
    written by hand, so asking the models would have shown a clean declaration
    while the database disagreed.
    """
    rows = db_session.execute(
        text(
            """
            select c.conrelid::regclass::text as child, c.confdeltype
            from pg_constraint c
            where c.contype = 'f'
              and c.confrelid = to_regclass('project_branches')
              and c.conrelid::regclass::text = any(:tables)
            """
        ),
        {"tables": list(_CONVERSATION_PLANE)},
    ).all()

    assert rows, "expected the conversation plane to reference project_branches"
    cascading = [child for child, action in rows if action == "c"]
    assert not cascading, (
        "these conversation-plane tables cascade on branch delete, so deleting a "
        f"branch destroys the operator's transcript: {cascading}"
    )


def test_soft_branch_purge_detaches_the_complete_conversation_plane(
    db_session: Session, project: Project, normal_user
) -> None:
    branch = _branch(db_session, project)
    with branch_scope(branch.id):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            user_id=normal_user.id,
            title="Durable branch conversation",
        )
        db_session.add(conversation)
        db_session.flush()
        message = Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            project_branch_id=branch.id,
            role="user",
            content="survive the soft delete",
        )
        goal = ConversationAgentGoal(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            project_id=project.id,
            project_branch_id=branch.id,
            user_id=normal_user.id,
            objective="preserve the transcript",
            status="complete",
        )
        tab = ConversationWorkspaceTab(
            conversation_id=conversation.id,
            project_branch_id=branch.id,
            position=0,
            workspace_kind="ontology",
            workspace_id=uuid.uuid4(),
        )
        db_session.add(message)
        db_session.add(goal)
        db_session.add(tab)
        db_session.flush()
        conversation.active_tab_id = tab.id
        db_session.commit()

    stages: list[str] = []
    report = purge_branch_state(
        db_session,
        branch_id=branch.id,
        publish_progress=lambda stage, _completed, _total, _records: stages.append(stage),
    )
    db_session.commit()

    assert report["detached_conversation_rows"] == {
        "conversation_agent_goals": 1,
        "conversation_workspace_tabs": 1,
        "conversations": 1,
        "messages": 1,
    }
    for table_name in _CONVERSATION_PLANE:
        remaining = db_session.execute(
            text(f"select count(*) from {table_name} where project_branch_id = :branch_id"),
            {"branch_id": str(branch.id)},
        ).scalar_one()
        assert remaining == 0, f"{table_name} remained attached to the retired branch"

    db_session.refresh(conversation)
    db_session.refresh(tab)
    assert conversation.active_tab_id is None
    assert tab.closed_at is not None
    assert stages[0] == "detaching_conversations"


def test_merge_purge_persists_conversation_rehome_before_later_cleanup_failure(
    db_session: Session,
    project: Project,
    normal_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = _branch(db_session, project)
    with branch_scope(branch.id):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            user_id=normal_user.id,
            title="Rehome before cleanup",
        )
        db_session.add(conversation)
        db_session.commit()

    def fail_after_rehome(*_args, **_kwargs):
        raise RuntimeError("simulated later cleanup failure")

    monkeypatch.setattr(branch_purge, "_unshared_branch_blob_keys", fail_after_rehome)
    with pytest.raises(RuntimeError, match="later cleanup failure"):
        purge_branch_state(
            db_session,
            branch_id=branch.id,
            commit_between_batches=True,
            commit_fence=lambda _session: None,
        )
    db_session.rollback()
    db_session.refresh(conversation)
    assert conversation.project_branch_id is None
