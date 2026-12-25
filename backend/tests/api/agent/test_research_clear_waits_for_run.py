"""Clearing a conversation cancels and waits for the active run before deleting."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.research import messages as messages_module
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project
from backend.tests.api.agent.conversation_test_helpers import seed_conversation

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class _FakeRunManager:
    """Records cancel/is_active calls; is_active returns True for the first
    ``active_polls`` polls then False, simulating a run that finishes
    persisting after cancel."""

    def __init__(self, *, active_polls: int) -> None:
        self.cancel_calls = 0
        self.is_active_calls = 0
        self._active_polls = active_polls

    async def cancel(self, conversation_id: uuid.UUID) -> bool:
        self.cancel_calls += 1
        return True

    async def is_active(self, conversation_id: uuid.UUID) -> bool:
        self.is_active_calls += 1
        return self.is_active_calls <= self._active_polls


def test_clear_cancels_and_waits_for_run_before_deleting(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    """Clear cancels the run and polls is_active until False before deleting
    messages, so the run's finally-persistence cannot write past the delete."""
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(tenant_id=project.tenant_id, conversation_id=conv.id, role="user", content="hello")
    )
    db_session.add(
        Message(
            tenant_id=project.tenant_id, conversation_id=conv.id, role="assistant", content="hi"
        )
    )
    db_session.commit()

    fake = _FakeRunManager(active_polls=2)
    monkeypatch.setattr(messages_module, "run_manager", fake)

    response = admin_client.post(f"/api/research/conversations/{conv.id}/clear")

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}
    assert fake.cancel_calls == 1
    # 2 True polls + the final False poll + the post-wait wipe guard.
    assert fake.is_active_calls == 4
    db_session.expire_all()
    assert db_session.exec(select(Message).where(Message.conversation_id == conv.id)).all() == []
    from backend.core.agent.goal_state import load_goal

    refreshed = db_session.get(Conversation, conv.id)
    assert load_goal(db_session, conv.id) is None
    assert refreshed.agent_plan_state is None


def test_clear_with_no_active_run_skips_wait(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    """When no run is active, is_active returns False on the first poll and the
    endpoint deletes immediately without waiting."""
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(tenant_id=project.tenant_id, conversation_id=conv.id, role="user", content="hello")
    )
    db_session.commit()

    fake = _FakeRunManager(active_polls=0)
    monkeypatch.setattr(messages_module, "run_manager", fake)

    response = admin_client.post(f"/api/research/conversations/{conv.id}/clear")

    assert response.status_code == 200, response.text
    assert fake.cancel_calls == 1
    # one wait-loop check plus the post-wait wipe guard
    assert fake.is_active_calls == 2
    db_session.expire_all()
    assert db_session.exec(select(Message).where(Message.conversation_id == conv.id)).all() == []


def test_clear_refuses_wipe_while_run_still_active(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    """A run that outlives the cancel wait blocks the wipe (409): deleting
    while the run persists loses operator messages and then the run
    resurrects its own context."""
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(
            tenant_id=project.tenant_id, conversation_id=conv.id, role="user", content="keep me"
        )
    )
    db_session.commit()

    class _StuckRunManager(_FakeRunManager):
        async def is_active(self, conversation_id: uuid.UUID) -> bool:
            self.is_active_calls += 1
            return True

    monkeypatch.setattr(messages_module, "run_manager", _StuckRunManager(active_polls=0))

    async def _instant_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(messages_module.asyncio, "sleep", _instant_sleep)

    response = admin_client.post(f"/api/research/conversations/{conv.id}/clear")
    assert response.status_code == 409

    surviving = db_session.exec(select(Message).where(Message.conversation_id == conv.id)).all()
    assert len(surviving) == 1
