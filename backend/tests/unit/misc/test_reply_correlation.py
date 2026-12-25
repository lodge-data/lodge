"""Joining an inbound Gmail thread back to the send that started it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.core.connectors.ingesters.record_ingester import record_source_path
from backend.models.base import utcnow
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.communications.reply_correlation import (
    REPLY_AT_PROPERTY,
    correlate_replies_for_project,
)
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback

pytestmark = pytest.mark.unit


def _draft(session: Session, project: Project, *, thread_id: str, sent_ago: timedelta) -> Entity:
    """An object that was sent for, carrying the thread id the adapter records."""
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="message_draft",
        canonical_name=f"draft {thread_id}",
        properties={},
    )
    session.add(entity)
    session.flush()
    apply_action_writeback(
        session,
        entity,
        properties={
            "provider_thread_id": thread_id,
            "sent_at": (utcnow() - sent_ago).isoformat(),
        },
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    session.flush()
    return entity


def _gmail_connector(session: Session, project: Project) -> ConnectorConfig:
    config = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="gmail",
        display_name="Gmail",
        credentials_encrypted="",
    )
    session.add(config)
    session.flush()
    return config


def _thread_document(
    session: Session,
    project: Project,
    config: ConnectorConfig,
    *,
    thread_id: str,
    touched_ago: timedelta,
) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_config_id=config.id,
        # Exactly what record_ingester composes for a Gmail thread.
        source_path=record_source_path(config.id, "threads", thread_id),
        title=f"thread {thread_id}",
    )
    session.add(document)
    session.flush()
    # updated_at carries an onupdate default, so set it explicitly and re-flush.
    document.updated_at = utcnow() - touched_ago
    session.add(document)
    session.flush()
    return document


def test_a_thread_touched_after_the_send_marks_the_object_replied(
    db_session: Session, project: Project
) -> None:
    """The transition the lifecycle could never make on its own."""
    entity = _draft(db_session, project, thread_id="t-100", sent_ago=timedelta(days=2))
    config = _gmail_connector(db_session, project)
    _thread_document(db_session, project, config, thread_id="t-100", touched_ago=timedelta(hours=1))

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["correlated"] == 1
    db_session.refresh(entity)
    assert entity.properties[REPLY_AT_PROPERTY]


def test_our_own_send_is_not_mistaken_for_a_reply(db_session: Session, project: Project) -> None:
    """Sending creates the thread, so a thread older than the send proves nothing.

    Without this the very act of sending would immediately mark the object
    replied, and every outreach lifecycle would skip its wait entirely.
    """
    _draft(db_session, project, thread_id="t-200", sent_ago=timedelta(hours=1))
    config = _gmail_connector(db_session, project)
    _thread_document(db_session, project, config, thread_id="t-200", touched_ago=timedelta(days=2))

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["correlated"] == 0


def test_correlation_is_idempotent_across_repeated_sweeps(
    db_session: Session, project: Project
) -> None:
    """The sweep runs every 5 minutes; a reply must be announced once, not 288 times."""
    _draft(db_session, project, thread_id="t-300", sent_ago=timedelta(days=2))
    config = _gmail_connector(db_session, project)
    _thread_document(db_session, project, config, thread_id="t-300", touched_ago=timedelta(hours=1))

    first = correlate_replies_for_project(db_session, project_id=project.id)
    second = correlate_replies_for_project(db_session, project_id=project.id)

    assert first["correlated"] == 1
    assert second["correlated"] == 0


def test_a_later_reply_in_the_same_thread_is_correlated_again(
    db_session: Session, project: Project
) -> None:
    """A conversation is not over after one reply."""
    _draft(db_session, project, thread_id="t-400", sent_ago=timedelta(days=5))
    config = _gmail_connector(db_session, project)
    document = _thread_document(
        db_session, project, config, thread_id="t-400", touched_ago=timedelta(days=3)
    )
    assert correlate_replies_for_project(db_session, project_id=project.id)["correlated"] == 1

    document.updated_at = utcnow() - timedelta(minutes=5)
    db_session.add(document)
    db_session.flush()

    assert correlate_replies_for_project(db_session, project_id=project.id)["correlated"] == 1


def test_a_thread_from_another_project_is_never_correlated(
    db_session: Session, project: Project
) -> None:
    """Thread ids are Gmail's, not ours, and two projects can hold the same one."""
    _draft(db_session, project, thread_id="t-500", sent_ago=timedelta(days=2))
    other = Project(
        tenant_id=project.tenant_id,
        name="Other Project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.flush()
    other_config = _gmail_connector(db_session, other)
    _thread_document(
        db_session,
        other,
        other_config,
        thread_id="t-500",
        touched_ago=timedelta(hours=1),
    )

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["correlated"] == 0


def test_a_send_with_no_thread_id_is_not_tracked(db_session: Session, project: Project) -> None:
    """Resend has no thread concept, so its sends are simply invisible here."""
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="message_draft",
        canonical_name="resend draft",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    apply_action_writeback(
        db_session,
        entity,
        properties={"provider_message_id": "resend-1", "sent_at": utcnow().isoformat()},
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    db_session.flush()

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["tracked"] == 0
    assert counts["correlated"] == 0


def test_a_wildcard_in_a_thread_id_cannot_match_another_thread(
    db_session: Session, project: Project
) -> None:
    """Thread ids are provider-supplied text and must never be pattern-matched.

    A "%" that reached a LIKE predicate would correlate a reply from an
    unrelated conversation onto this object.
    """
    _draft(db_session, project, thread_id="%", sent_ago=timedelta(days=2))
    config = _gmail_connector(db_session, project)
    _thread_document(db_session, project, config, thread_id="t-600", touched_ago=timedelta(hours=1))

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["tracked"] == 1
    assert counts["correlated"] == 0


def test_many_tracked_threads_are_all_checked(db_session: Session, project: Project) -> None:
    """Coverage must not depend on how the candidate set is queried."""
    config = _gmail_connector(db_session, project)
    total = 250
    for index in range(total):
        thread_id = f"t-batch-{index}"
        _draft(db_session, project, thread_id=thread_id, sent_ago=timedelta(days=2))
        _thread_document(
            db_session, project, config, thread_id=thread_id, touched_ago=timedelta(hours=1)
        )

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["tracked"] == total
    assert counts["correlated"] == total


def test_outbound_only_thread_ingested_after_send_is_not_falsely_correlated(
    db_session: Session, project: Project
) -> None:
    """First sync after sending ingests our own SENT message; that is not a reply."""
    entity = _draft(db_session, project, thread_id="t-sent-only", sent_ago=timedelta(hours=2))
    config = _gmail_connector(db_session, project)
    doc = _thread_document(
        db_session, project, config, thread_id="t-sent-only", touched_ago=timedelta(minutes=5)
    )
    doc.extra_metadata = {
        "gmail_thread_id": "t-sent-only",
        "has_inbound_reply": False,
        "latest_inbound_at": None,
    }
    db_session.add(doc)
    db_session.flush()

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["correlated"] == 0
    db_session.refresh(entity)
    assert REPLY_AT_PROPERTY not in (entity.properties or {})


def test_inbound_reply_metadata_timestamp_drives_correlation(
    db_session: Session, project: Project
) -> None:
    """Correlation uses latest_inbound_at from Gmail metadata rather than re-sync time."""
    entity = _draft(db_session, project, thread_id="t-inbound-meta", sent_ago=timedelta(days=2))
    config = _gmail_connector(db_session, project)
    reply_at = (utcnow() - timedelta(hours=6)).replace(microsecond=0)
    doc = _thread_document(
        db_session, project, config, thread_id="t-inbound-meta", touched_ago=timedelta(minutes=1)
    )
    doc.extra_metadata = {
        "gmail_thread_id": "t-inbound-meta",
        "has_inbound_reply": True,
        "latest_inbound_at": reply_at.isoformat(),
    }
    db_session.add(doc)
    db_session.flush()

    counts = correlate_replies_for_project(db_session, project_id=project.id)

    assert counts["correlated"] == 1
    db_session.refresh(entity)
    assert entity.properties[REPLY_AT_PROPERTY] == reply_at.isoformat()
