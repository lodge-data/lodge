"""Integration tests for API key lifecycle DomainEvents."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.modules.api_keys import (
    ISSUED_VERB,
    REVOKED_VERB,
    issue_api_key,
    revoke_api_key,
    revoke_idle_keys,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _events_for(session: Session, *, verb: str) -> list[DomainEvent]:
    """Return DomainEvents matching ``verb`` in chronological order."""
    return list(
        session.scalars(
            select(DomainEvent)
            .where(DomainEvent.verb == verb)
            .order_by(DomainEvent.emitted_at.asc())
        )
    )


def _issue(
    session: Session,
    admin: User,
    *,
    name: str = "test",
    user_id: uuid.UUID | None = None,
    expires_at: datetime | None = None,
) -> ApiKey:
    issued = issue_api_key(
        session,
        name=name,
        user_id=user_id or admin.id,
        created_by=admin.id,
        expires_at=expires_at,
    )
    session.commit()
    return session.get(ApiKey, issued.id)


# ---------------------------------------------------------------------------
# Issuance emits api_key.issued
# ---------------------------------------------------------------------------


class TestIssuanceEvent:
    def test_event_emitted_on_issue(self, db_session: Session, admin_user: User) -> None:
        before = _events_for(db_session, verb=ISSUED_VERB)
        _issue(db_session, admin_user)
        after = _events_for(db_session, verb=ISSUED_VERB)
        assert len(after) == len(before) + 1

    def test_event_carries_actor(self, db_session: Session, admin_user: User) -> None:
        _issue(db_session, admin_user)
        events = _events_for(db_session, verb=ISSUED_VERB)
        assert events[-1].actor_id == admin_user.id

    def test_payload_shape_no_secrets(self, db_session: Session, admin_user: User) -> None:
        # The payload MUST carry the row's identifying metadata
        # but MUST NOT carry the SHA-256 hash or anything that
        # could be used to reconstruct the plaintext.
        row = _issue(db_session, admin_user, name="audit-probe")
        events = _events_for(db_session, verb=ISSUED_VERB)
        payload = events[-1].payload
        assert payload["api_key_id"] == str(row.id)
        assert payload["name"] == "audit-probe"
        assert payload["key_prefix"] == row.key_prefix
        assert payload["principal_kind"] == "user"
        assert payload["principal_id"] == str(admin_user.id)
        assert payload["expires_at"] is None
        assert payload["revoked_at"] is None
        # Defense-in-depth: no secret-bearing keys appear under
        # any name. A future code change that accidentally adds
        # ``key_hash`` or ``plaintext`` to the payload trips this.
        forbidden = {"key_hash", "plaintext", "secret", "password", "hash"}
        assert not (set(payload.keys()) & forbidden)

    def test_expires_at_round_trips_in_payload(self, db_session: Session, admin_user: User) -> None:
        future = datetime.now(timezone.utc) + timedelta(days=30)
        _issue(db_session, admin_user, expires_at=future)
        events = _events_for(db_session, verb=ISSUED_VERB)
        assert events[-1].payload["expires_at"] is not None


# ---------------------------------------------------------------------------
# Manual revocation emits api_key.revoked with reason="manual"
# ---------------------------------------------------------------------------


class TestManualRevocationEvent:
    def test_event_emitted_on_revoke(self, db_session: Session, admin_user: User) -> None:
        row = _issue(db_session, admin_user)
        before = _events_for(db_session, verb=REVOKED_VERB)
        revoke_api_key(db_session, key_id=row.id, actor_id=admin_user.id)
        db_session.commit()
        after = _events_for(db_session, verb=REVOKED_VERB)
        assert len(after) == len(before) + 1

    def test_revoke_payload_carries_manual_reason(
        self, db_session: Session, admin_user: User
    ) -> None:
        row = _issue(db_session, admin_user)
        revoke_api_key(db_session, key_id=row.id, actor_id=admin_user.id)
        db_session.commit()
        events = _events_for(db_session, verb=REVOKED_VERB)
        payload = events[-1].payload
        assert payload["reason"] == "manual"
        assert payload["api_key_id"] == str(row.id)
        # revoked_at on the payload reflects the post-revoke state.
        assert payload["revoked_at"] is not None

    def test_revoke_actor_attribution(self, db_session: Session, admin_user: User) -> None:
        row = _issue(db_session, admin_user)
        revoke_api_key(db_session, key_id=row.id, actor_id=admin_user.id)
        db_session.commit()
        events = _events_for(db_session, verb=REVOKED_VERB)
        assert events[-1].actor_id == admin_user.id

    def test_revoke_without_actor_id_records_system(
        self, db_session: Session, admin_user: User
    ) -> None:
        # actor_id=None signals system-driven revocation (e.g. a
        # future scheduled-task wrapper). The event still lands but
        # actor_id is NULL on the row.
        row = _issue(db_session, admin_user)
        revoke_api_key(db_session, key_id=row.id)
        db_session.commit()
        events = _events_for(db_session, verb=REVOKED_VERB)
        assert events[-1].actor_id is None

    def test_already_revoked_does_not_emit_second_event(
        self, db_session: Session, admin_user: User
    ) -> None:
        row = _issue(db_session, admin_user)
        revoke_api_key(db_session, key_id=row.id, actor_id=admin_user.id)
        db_session.commit()
        before = _events_for(db_session, verb=REVOKED_VERB)
        # Re-revoke raises (anti-enumeration); event count stays the
        # same. This guards against an accidental "log an event in
        # the catch handler" change.
        from backend.modules.api_keys import ApiKeyNotFoundError

        with pytest.raises(ApiKeyNotFoundError):
            revoke_api_key(db_session, key_id=row.id, actor_id=admin_user.id)
        after = _events_for(db_session, verb=REVOKED_VERB)
        assert len(after) == len(before)


# ---------------------------------------------------------------------------
# Idle sweep emits one api_key.revoked per row with reason="idle"
# ---------------------------------------------------------------------------


class TestIdleSweepEvents:
    def test_one_event_per_revoked_row(self, db_session: Session, admin_user: User) -> None:
        # Two idle keys, one fresh.
        idle_a = _issue(db_session, admin_user, name="a")
        idle_b = _issue(db_session, admin_user, name="b")
        _issue(db_session, admin_user, name="fresh")  # not idle
        for row in (idle_a, idle_b):
            row.last_used_at = datetime.now(timezone.utc) - timedelta(days=120)
            db_session.add(row)
        db_session.commit()
        before = _events_for(db_session, verb=REVOKED_VERB)
        revoke_idle_keys(db_session, idle_days=90, actor_id=admin_user.id)
        db_session.commit()
        after = _events_for(db_session, verb=REVOKED_VERB)
        # Exactly two new events — one per revoked row.
        assert len(after) == len(before) + 2
        new_events = after[len(before) :]
        # Each carries reason="idle" + the threshold for context.
        for evt in new_events:
            assert evt.payload["reason"] == "idle"
            assert evt.payload["idle_days_threshold"] == 90

    def test_zero_revoked_zero_events(self, db_session: Session, admin_user: User) -> None:
        # No idle keys → no events emitted.
        _issue(db_session, admin_user, name="active")
        before = _events_for(db_session, verb=REVOKED_VERB)
        revoke_idle_keys(db_session, idle_days=90, actor_id=admin_user.id)
        db_session.commit()
        after = _events_for(db_session, verb=REVOKED_VERB)
        assert len(after) == len(before)

    def test_idle_event_actor_attribution(self, db_session: Session, admin_user: User) -> None:
        row = _issue(db_session, admin_user)
        row.last_used_at = datetime.now(timezone.utc) - timedelta(days=120)
        db_session.add(row)
        db_session.commit()
        before_count = len(_events_for(db_session, verb=REVOKED_VERB))
        revoke_idle_keys(db_session, idle_days=90, actor_id=admin_user.id)
        db_session.commit()
        events = _events_for(db_session, verb=REVOKED_VERB)
        new_events = events[before_count:]
        assert len(new_events) == 1
        assert new_events[0].actor_id == admin_user.id


# ---------------------------------------------------------------------------
# Defense in depth: payload never carries the hash or plaintext
# ---------------------------------------------------------------------------


class TestPayloadSecretScrub:
    def test_issuance_payload_never_contains_hash(
        self, db_session: Session, admin_user: User
    ) -> None:
        row = _issue(db_session, admin_user)
        events = _events_for(db_session, verb=ISSUED_VERB)
        payload_str = str(events[-1].payload)
        assert row.key_hash not in payload_str

    def test_revocation_payload_never_contains_hash(
        self, db_session: Session, admin_user: User
    ) -> None:
        row = _issue(db_session, admin_user)
        revoke_api_key(db_session, key_id=row.id, actor_id=admin_user.id)
        db_session.commit()
        events = _events_for(db_session, verb=REVOKED_VERB)
        payload_str = str(events[-1].payload)
        assert row.key_hash not in payload_str
