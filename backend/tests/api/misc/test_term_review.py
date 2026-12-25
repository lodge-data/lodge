"""Tests for the term review workflow."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.modules.glossary import (
    IllegalStatusTransitionError,
    UnknownTermStatusError,
    create_term,
    propose_term,
    transition_status,
)

pytestmark = pytest.mark.integration


class TestProposeTerm:
    def test_creates_with_proposed_status(self, db_session: Session) -> None:
        t = propose_term(db_session, term="New Concept")
        db_session.commit()
        assert t.status == "proposed"

    def test_emits_propose_event(self, db_session: Session) -> None:
        t = propose_term(db_session, term="Tracked")
        db_session.commit()
        events = list(
            db_session.scalars(select(DomainEvent).where(DomainEvent.asset_id == t.id)).all()
        )
        verbs = [e.verb for e in events]
        assert "glossary.term.proposed" in verbs


class TestTransitionStatus:
    def test_proposed_to_approved(self, db_session: Session) -> None:
        t = propose_term(db_session, term="Flow")
        db_session.commit()
        updated = transition_status(db_session, t.id, new_status="approved")
        db_session.commit()
        assert updated is not None
        assert updated.status == "approved"

    def test_approved_to_deprecated(self, db_session: Session) -> None:
        t = create_term(db_session, term="Retiring")  # defaults to approved
        db_session.commit()
        updated = transition_status(db_session, t.id, new_status="deprecated")
        db_session.commit()
        assert updated is not None
        assert updated.status == "deprecated"

    def test_deprecated_to_approved(self, db_session: Session) -> None:
        t = create_term(db_session, term="Revive", status="deprecated")
        db_session.commit()
        updated = transition_status(db_session, t.id, new_status="approved")
        db_session.commit()
        assert updated.status == "approved"

    def test_approved_to_proposed_illegal(self, db_session: Session) -> None:
        t = create_term(db_session, term="Steady")
        db_session.commit()
        with pytest.raises(IllegalStatusTransitionError):
            transition_status(db_session, t.id, new_status="proposed")

    def test_proposed_to_proposed_is_noop(self, db_session: Session) -> None:
        t = propose_term(db_session, term="Stable")
        db_session.commit()
        before = list(db_session.scalars(select(DomainEvent)).all())
        updated = transition_status(db_session, t.id, new_status="proposed")
        db_session.commit()
        assert updated is not None and updated.status == "proposed"
        after = list(db_session.scalars(select(DomainEvent)).all())
        # No additional event fired for the no-op.
        assert len(after) == len(before)

    def test_missing_term_returns_none(self, db_session: Session) -> None:
        assert transition_status(db_session, uuid.uuid4(), new_status="approved") is None

    def test_unknown_status_raises(self, db_session: Session) -> None:
        t = create_term(db_session, term="Any")
        db_session.commit()
        with pytest.raises(UnknownTermStatusError):
            transition_status(db_session, t.id, new_status="bogus")

    def test_event_fires_on_transition(self, db_session: Session) -> None:
        t = create_term(db_session, term="Retire")
        db_session.commit()
        transition_status(db_session, t.id, new_status="deprecated")
        db_session.commit()
        events = list(
            db_session.scalars(
                select(DomainEvent).where(
                    DomainEvent.asset_id == t.id,
                    DomainEvent.verb == "glossary.term.deprecated",
                )
            ).all()
        )
        assert len(events) == 1


class TestTransitionAPI:
    def test_approve_via_endpoint(self, admin_client, db_session: Session) -> None:
        t = propose_term(db_session, term="Viaapi")
        db_session.commit()
        res = admin_client.post(
            f"/api/admin/glossary/{t.id}/transition",
            json={"new_status": "approved"},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "approved"

    def test_illegal_transition_is_400(self, admin_client, db_session: Session) -> None:
        t = create_term(db_session, term="Canon")  # approved default
        db_session.commit()
        res = admin_client.post(
            f"/api/admin/glossary/{t.id}/transition",
            json={"new_status": "proposed"},
        )
        assert res.status_code == 400

    def test_missing_term_is_404(self, admin_client) -> None:
        res = admin_client.post(
            f"/api/admin/glossary/{uuid.uuid4()}/transition",
            json={"new_status": "approved"},
        )
        assert res.status_code == 404

    def test_propose_endpoint(self, admin_client) -> None:
        res = admin_client.post(
            "/api/admin/glossary/propose",
            json={"term": "FromAPI"},
        )
        assert res.status_code == 201
        assert res.json()["status"] == "proposed"
