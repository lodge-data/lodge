"""Tests for the audit log service module.

Covers the record_event helper: actor extraction, audit detail fidelity,
user-agent full-value preservation, best-effort failure handling, and required audit
write failures.
"""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest

from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import AuditLogWriteError, _copy_details, record_event

pytestmark = pytest.mark.unit


def _make_actor(email: str = "alice@example.org", user_id: str | None = None) -> AuthUser:
    return AuthUser(
        user_id=user_id or str(uuid.uuid4()),
        email=email,
        display_name="Alice",
        is_admin=False,
    )


class TestCopyDetails:
    def test_empty_dict_returns_empty(self):
        assert _copy_details({}) == {}

    def test_non_string_values_pass_through(self):
        assert _copy_details({"count": 42, "ok": True, "items": [1, 2, 3]}) == {
            "count": 42,
            "ok": True,
            "items": [1, 2, 3],
        }

    def test_short_strings_pass_through(self):
        assert _copy_details({"name": "alice"}) == {"name": "alice"}

    def test_long_strings_are_preserved(self):
        long_value = "x" * 5000
        result = _copy_details({"stack": long_value})

        assert result["stack"] == long_value


class TestRecordEvent:
    def _fake_session(self) -> MagicMock:
        """Return a MagicMock that records session.add + session.commit calls.

        ``session.scalars(...).first()`` returns None so the hash
        chain treats each test write as the first row — the
        chain itself is exercised against a real DB in
        ``test_audit_chain.py``; these tests care about event
        shape and truncation, not chain math.
        """
        session = MagicMock()
        session.add = MagicMock()
        session.commit = MagicMock()
        session.rollback = MagicMock()
        scalars_result = MagicMock()
        scalars_result.first = MagicMock(return_value=None)
        session.scalars = MagicMock(return_value=scalars_result)
        session.get = MagicMock(return_value=None)
        # ``acquire_chain_lock`` calls session.execute — a no-op
        # MagicMock is sufficient since we're not asserting on
        # lock behavior here.
        session.execute = MagicMock()
        return session

    def test_records_event_with_actor(self):
        session = self._fake_session()
        actor = _make_actor()

        record_event(
            session=session,
            event_type="login.success",
            actor=actor,
            ip_address="10.0.0.1",
        )

        assert session.add.call_count == 1
        assert session.commit.call_count == 1
        entry = session.add.call_args[0][0]
        assert entry.event_type == "login.success"
        assert entry.outcome == "success"
        assert entry.actor_email == actor.email
        assert str(entry.actor_user_id) == actor.user_id
        assert entry.ip_address == "10.0.0.1"

    def test_records_event_without_actor_uses_email(self):
        session = self._fake_session()

        record_event(
            session=session,
            event_type="login.failure",
            outcome="failure",
            actor_email="attacker@example.org",
            ip_address="1.2.3.4",
            details={"reason": "invalid_credentials"},
        )

        entry = session.add.call_args[0][0]
        assert entry.actor_user_id is None
        assert entry.actor_email == "attacker@example.org"
        assert entry.outcome == "failure"
        assert entry.details == {"reason": "invalid_credentials"}

    def test_invalid_user_id_falls_back_to_none(self):
        session = self._fake_session()
        actor = _make_actor(user_id="not-a-uuid")

        record_event(session=session, event_type="logout", actor=actor)

        entry = session.add.call_args[0][0]
        assert entry.actor_user_id is None
        assert entry.actor_email == actor.email

    def test_user_agent_preview_keeps_full_value_in_details(self):
        session = self._fake_session()
        actor = _make_actor()
        full_user_agent = "x" * 1000

        record_event(
            session=session,
            event_type="login.success",
            actor=actor,
            user_agent=full_user_agent,
            details={"reason": "browser"},
        )

        entry = session.add.call_args[0][0]
        assert len(entry.user_agent) == 512
        assert entry.user_agent.endswith("...")
        assert entry.details["reason"] == "browser"
        assert entry.details["_full_user_agent"] == full_user_agent
        assert entry.details["_user_agent_preview"] == {
            "value": entry.user_agent,
            "truncated": True,
            "original_length": len(full_user_agent),
        }

    def test_details_preserve_long_strings(self):
        session = self._fake_session()
        actor = _make_actor()
        note = "y" * 5000

        record_event(
            session=session,
            event_type="admin.user.update",
            actor=actor,
            details={"note": note},
        )

        entry = session.add.call_args[0][0]
        assert entry.details["note"] == note

    def test_commit_failure_does_not_propagate(self):
        session = self._fake_session()
        session.commit.side_effect = RuntimeError("db down")
        actor = _make_actor()

        # Must not raise — audit log failures should never break the
        # calling request.
        record_event(session=session, event_type="login.success", actor=actor)

        assert session.rollback.call_count == 1

    def test_required_commit_failure_propagates(self):
        session = self._fake_session()
        session.commit.side_effect = RuntimeError("db down")
        actor = _make_actor()

        with pytest.raises(AuditLogWriteError):
            record_event(
                session=session,
                event_type="dlp.scan",
                actor=actor,
                required=True,
            )

        assert session.rollback.call_count == 1

    def test_default_outcome_is_success(self):
        session = self._fake_session()
        record_event(
            session=session,
            event_type="admin.user.create",
            actor=_make_actor(),
        )
        entry = session.add.call_args[0][0]
        assert entry.outcome == "success"

    def test_details_default_to_empty_dict(self):
        session = self._fake_session()
        record_event(
            session=session,
            event_type="logout",
            actor=_make_actor(),
        )
        entry = session.add.call_args[0][0]
        assert entry.details == {}

    def test_target_fields_passed_through(self):
        session = self._fake_session()
        record_event(
            session=session,
            event_type="backup.delete",
            actor=_make_actor(),
            target_type="backup",
            target_id="lodge-20260407.dump",
        )
        entry = session.add.call_args[0][0]
        assert entry.target_type == "backup"
        assert entry.target_id == "lodge-20260407.dump"
