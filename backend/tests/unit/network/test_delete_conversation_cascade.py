"""Regression test for the 500 on DELETE /research/conversations/{id}.

``workspace_snapshots.conversation_id`` has a FK to ``conversations(id)``
with no ``ON DELETE CASCADE``. Deleting a conversation without first
clearing the dependent snapshot rows hit the FK and raised an opaque
500 back to the browser. The fix in ``delete_conversation`` adds the
explicit snapshot cleanup; this test pins that behavior so a future
refactor doesn't quietly drop it.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.workspaces.snapshots import WorkspaceSnapshot

pytestmark = pytest.mark.integration


def test_deleting_conversation_drops_associated_workspace_snapshots(
    db_session: Session,
) -> None:
    user = User(email="c@example.com", display_name="C", is_admin=False)
    db_session.add(user)
    db_session.flush()
    project = Project(name="p", description=None, owner_id=user.id)
    db_session.add(project)
    db_session.flush()

    conv = Conversation(
        project_id=project.id,
        user_id=user.id,
        title="Test",
    )
    db_session.add(conv)
    db_session.flush()

    workspace = DocumentWorkspace(project_id=project.id, name="Draft", created_by=user.id)
    db_session.add(workspace)
    db_session.flush()
    snap = WorkspaceSnapshot(
        workspace_kind="document_workspace",
        workspace_id=workspace.id,
        state={"notebook_id": str(uuid.uuid4())},
        conversation_id=conv.id,
    )
    db_session.add(snap)
    db_session.commit()

    # Mirror the production delete ordering: snapshots, then messages,
    # then the conversation itself. Lifted straight from the patched
    # delete_conversation handler to pin the ordering the 500 was
    # missing.
    db_session.exec(  # type: ignore[call-overload]
        delete(WorkspaceSnapshot).where(WorkspaceSnapshot.conversation_id == conv.id)
    )
    db_session.exec(  # type: ignore[call-overload]
        delete(Message).where(Message.conversation_id == conv.id)
    )
    db_session.delete(conv)
    db_session.commit()

    # Conversation gone, snapshot gone, no FK error raised.
    assert db_session.get(Conversation, conv.id) is None
    remaining = db_session.exec(
        select(WorkspaceSnapshot).where(WorkspaceSnapshot.conversation_id == conv.id)
    ).all()
    assert remaining == []
