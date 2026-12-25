"""API tests for mid-run conversation steering."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.core.agent.steering as steering
from backend.models.access.users import User
from backend.models.communications.conversations import Message
from backend.models.projects.projects import Project
from backend.tests.api.agent.conversation_test_helpers import (
    auth_headers,
    install_stream_fakes,
    seed_conversation,
)

pytestmark = pytest.mark.integration


class TestSteerConversation:
    def test_steer_queues_message_and_persists_transcript_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        redis_client,
    ):
        conv = seed_conversation(db_session, project, admin_user)
        steering.mark_run_active(conv.id)

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/steer",
            json={"text": "Only code the first two documents."},
        )

        assert response.status_code == 202, response.text
        body = response.json()
        assert body["status"] == "queued"
        assert body["created_at"]
        msg = db_session.get(Message, uuid.UUID(body["message_id"]))
        assert msg is not None
        assert msg.conversation_id == conv.id
        assert msg.role == "user"
        assert msg.content == "Only code the first two documents."
        assert msg.metadata_json == {"steering": True}
        assert steering.drain_steering_texts(conv.id) == [
            "Only code the first two documents."
        ]

    def test_steer_404s_when_no_run_is_active(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        redis_client,
    ):
        conv = seed_conversation(db_session, project, admin_user)

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/steer",
            json={"text": "Too late."},
        )

        assert response.status_code == 404
        # Nothing persisted: the client falls back to queue-and-resubmit,
        # so a transcript row here would duplicate the message.
        messages = list(
            db_session.exec(
                select(Message).where(Message.conversation_id == conv.id)
            ).all()
        )
        assert messages == []
        assert steering.drain_steering_texts(conv.id) == []

    def test_steer_404s_for_non_owner(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
        normal_user: User,
        redis_client,
    ):
        project = Project(
            id=uuid.uuid4(),
            name="Admin project",
            owner_id=admin_user.id,
        )
        db_session.add(project)
        db_session.commit()
        db_session.refresh(project)
        conv = seed_conversation(db_session, project, admin_user)
        steering.mark_run_active(conv.id)

        response = client.post(
            f"/api/research/conversations/{conv.id}/steer",
            json={"text": "hijack"},
            headers=auth_headers(normal_user),
        )

        assert response.status_code == 404
        assert steering.drain_steering_texts(conv.id) == []

    def test_steer_rejects_blank_text(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        redis_client,
    ):
        conv = seed_conversation(db_session, project, admin_user)
        steering.mark_run_active(conv.id)

        response = admin_client.post(
            f"/api/research/conversations/{conv.id}/steer",
            json={"text": "   "},
        )

        assert response.status_code == 422
        assert steering.drain_steering_texts(conv.id) == []

    def test_steer_404s_for_missing_conversation(
        self,
        admin_client: TestClient,
        redis_client,
    ):
        response = admin_client.post(
            f"/api/research/conversations/{uuid.uuid4()}/steer",
            json={"text": "anyone there?"},
        )
        assert response.status_code == 404


class TestStreamSteeringWindow:
    def test_stream_closes_window_and_saves_leftover_steering(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
        redis_client,
    ):
        """A message that races past the loop's last drain still lands in
        the saved turn history, and the steering window is closed when
        the stream ends so later steer POSTs 404."""
        install_stream_fakes(monkeypatch, session_factory)
        conv = seed_conversation(db_session, project, admin_user)
        # The fake loop ignores steering_drain, so this message stays
        # queued until the route's final drain -- exactly the
        # enqueued-after-last-drain race.
        steering.mark_run_active(conv.id)
        steering.enqueue_steering_message(conv.id, "late steer")

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "Run something long",
                "project_id": str(project.id),
                "conversation_id": str(conv.id),
            },
        )

        assert response.status_code == 200, response.text
        assert steering.is_run_active(conv.id) is False
        assert steering.drain_steering_texts(conv.id) == []
        db_session.expire_all()
        assistant = db_session.exec(
            select(Message)
            .where(
                Message.conversation_id == conv.id,
                Message.role == "assistant",
            )
            .order_by(Message.created_at)
        ).first()
        assert assistant is not None
        full_messages = (assistant.metadata_json or {}).get("full_messages") or []
        assert {"role": "user", "content": "[operator steering] late steer"} in (
            full_messages
        )
