"""Transcript GET: read-time bounding of legacy tool results + ETag/304.

research_events can be nearly all of this endpoint's bytes, most of it single
unbounded ``tool_result.result`` payloads persisted before write-time bounding. These tests pin
the two responses: legacy rows come back bounded (with the stored row NEVER modified — the
source of truth is sacred), and unchanged transcripts revalidate as 304s.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.communications.conversations import Message
from backend.models.projects.projects import Project
from backend.tests.api.agent.conversation_test_helpers import seed_conversation

pytestmark = pytest.mark.integration


def _seed_message(db_session: Session, conversation, *, metadata: dict) -> Message:
    message = Message(
        id=uuid.uuid4(),
        tenant_id=conversation.tenant_id,
        conversation_id=conversation.id,
        role="assistant",
        content="done",
        metadata_json=metadata,
    )
    db_session.add(message)
    db_session.commit()
    db_session.refresh(message)
    return message


def test_legacy_oversized_tool_result_is_bounded_at_read(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    fat_rows = [{"athlete": f"rower-{i}", "season": 2026} for i in range(5000)]
    message = _seed_message(
        db_session,
        conversation,
        metadata={
            "research_events": [
                {"type": "tool_start", "tool": "query_ontology", "input": {}},
                {"type": "tool_result", "tool": "query_ontology", "result": {"rows": fat_rows}},
            ]
        },
    )

    response = admin_client.get(f"/api/research/conversations/{conversation.id}")
    assert response.status_code == 200, response.text
    (payload,) = response.json()
    result = payload["metadata_json"]["research_events"][1]["result"]
    assert len(result["rows"]) < 5000
    assert result["truncated"] is True
    assert result["_ui_bounded"]["rows"]["total"] == 5000

    # The stored row is the source of truth and must be untouched: bounding
    # is a read-time projection, never a write-back.
    db_session.expire_all()
    stored = db_session.get(Message, message.id)
    stored_result = stored.metadata_json["research_events"][1]["result"]
    assert len(stored_result["rows"]) == 5000
    assert "truncated" not in stored_result


def test_small_tool_results_pass_through_unchanged(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    events = [{"type": "tool_result", "tool": "t", "result": {"rows": [{"a": 1}]}}]
    _seed_message(db_session, conversation, metadata={"research_events": events})

    response = admin_client.get(f"/api/research/conversations/{conversation.id}")
    assert response.status_code == 200
    (payload,) = response.json()
    assert payload["metadata_json"]["research_events"] == events


def test_unchanged_transcript_revalidates_as_304(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    _seed_message(db_session, conversation, metadata={})

    first = admin_client.get(f"/api/research/conversations/{conversation.id}")
    assert first.status_code == 200
    etag = first.headers["ETag"]

    revalidation = admin_client.get(
        f"/api/research/conversations/{conversation.id}",
        headers={"If-None-Match": etag},
    )
    assert revalidation.status_code == 304
    assert revalidation.headers["ETag"] == etag

    _seed_message(db_session, conversation, metadata={})
    after_append = admin_client.get(
        f"/api/research/conversations/{conversation.id}",
        headers={"If-None-Match": etag},
    )
    assert after_append.status_code == 200
    assert after_append.headers["ETag"] != etag
    assert len(after_append.json()) == 2


def test_in_place_row_rewrite_changes_the_etag(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A checkpoint rewrite (same row count) must invalidate the validator."""
    conversation = seed_conversation(db_session, project, admin_user)
    message = _seed_message(db_session, conversation, metadata={})
    first = admin_client.get(f"/api/research/conversations/{conversation.id}")
    etag = first.headers["ETag"]

    message.content = "rewritten by a later checkpoint"
    db_session.add(message)
    db_session.commit()

    revalidation = admin_client.get(
        f"/api/research/conversations/{conversation.id}",
        headers={"If-None-Match": etag},
    )
    assert revalidation.status_code == 200
    assert revalidation.headers["ETag"] != etag
