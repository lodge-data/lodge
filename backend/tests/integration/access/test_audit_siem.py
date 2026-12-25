"""SIEM webhook sink.

Coverage:
- Per-kind payload formatters (generic / splunk_hec / elastic_ecs)
  produce the right top-level shape.
- ``matches_filter`` honours prefix scoping with NULL/empty meaning
  "deliver everything".
- Worker delivery applies kind + filter + auth header correctly,
  records outcomes, and never echoes the auth header in the row.
- Admin CRUD validates kind, event_filter, auth_header_name, and
  Fernet-wraps auth_header_value at write time.
"""

from __future__ import annotations

import json
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.connectors.security.crypto import decrypt_string
from backend.enterprise.audit.siem import format_for_kind
from backend.models.audit.destinations import (
    KIND_ELASTIC_ECS,
    KIND_GENERIC,
    KIND_SPLUNK_HEC,
    AuditDestination,
    matches_filter,
)
from backend.models.audit.logs import AuditLog

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Pure formatters
# ---------------------------------------------------------------------------


class TestFormatForKind:
    def _common_kwargs(self) -> dict:
        return dict(
            event_id="11111111-1111-1111-1111-111111111111",
            event_type="admin.gdpr.export",
            outcome="success",
            created_at="2026-05-02T20:00:00+00:00",
            actor_user_id="22222222-2222-2222-2222-222222222222",
            actor_email="admin@example.com",
            target_type="user",
            target_id="33333333-3333-3333-3333-333333333333",
            ip_address="10.0.0.1",
            details={"sections": 5, "truncated_any": False},
        )

    def test_generic_envelope(self) -> None:
        body = format_for_kind(KIND_GENERIC, **self._common_kwargs())
        decoded = json.loads(body)
        assert decoded["id"] == "11111111-1111-1111-1111-111111111111"
        assert decoded["event_type"] == "admin.gdpr.export"
        assert decoded["actor"] == {
            "user_id": "22222222-2222-2222-2222-222222222222",
            "email": "admin@example.com",
        }
        assert decoded["target"] == {
            "type": "user",
            "id": "33333333-3333-3333-3333-333333333333",
        }
        assert decoded["details"]["sections"] == 5

    def test_splunk_hec_envelope(self) -> None:
        body = format_for_kind(KIND_SPLUNK_HEC, **self._common_kwargs())
        decoded = json.loads(body)
        # Splunk HEC requires an outer envelope with `event` + `time`.
        assert decoded["sourcetype"] == "lodge:audit"
        assert decoded["source"] == "lodge:audit"
        assert decoded["host"] == "lodge"
        assert "time" in decoded
        assert decoded["event"]["event_type"] == "admin.gdpr.export"
        assert decoded["event"]["actor_user_id"] == "22222222-2222-2222-2222-222222222222"

    def test_elastic_ecs_envelope(self) -> None:
        body = format_for_kind(KIND_ELASTIC_ECS, **self._common_kwargs())
        decoded = json.loads(body)
        # ECS top-level fields.
        assert "@timestamp" in decoded
        assert decoded["event"]["kind"] == "event"
        assert decoded["event"]["action"] == "gdpr.export"
        # admin.* maps to "configuration".
        assert decoded["event"]["category"] == ["configuration"]
        assert decoded["event"]["outcome"] == "success"
        assert decoded["user"]["email"] == "admin@example.com"
        assert decoded["client"]["ip"] == "10.0.0.1"
        # Raw event_type preserved.
        assert decoded["lodge"]["event_type"] == "admin.gdpr.export"

    def test_ecs_categories_by_prefix(self) -> None:
        cases = {
            "auth.failed_login": "authentication",
            "admin.foo": "configuration",
            "dlp.scan": "intrusion_detection",
            "share.link.redeemed": "file",
            "embed.redeemed": "file",
            "ferpa.flag_changed": "configuration",
            "unknown.thing": "web",  # fallback
        }
        for event_type, expected in cases.items():
            kwargs = self._common_kwargs()
            kwargs["event_type"] = event_type
            body = format_for_kind(KIND_ELASTIC_ECS, **kwargs)
            decoded = json.loads(body)
            assert decoded["event"]["category"] == [expected], event_type

    def test_unknown_kind_raises_value_error(self) -> None:
        """Silent fallback would mis-deliver mis-shaped payloads
        to a SIEM expecting a specific schema. Raise loudly so a
        developer adding a kind to ALL_KINDS without the matching
        formatter gets a clear failure that lands in last_error."""
        with pytest.raises(ValueError, match="unhandled kind"):
            format_for_kind("future_siem_x", **self._common_kwargs())


# ---------------------------------------------------------------------------
# matches_filter
# ---------------------------------------------------------------------------


class TestMatchesFilter:
    def test_null_filter_delivers_all(self) -> None:
        assert matches_filter("any.event", None) is True

    def test_empty_filter_delivers_nothing(self) -> None:
        """/security: explicit empty list pauses the
        destination. An admin who clears the filter intending to
        stop deliveries should not accidentally re-enable the
        firehose."""
        assert matches_filter("any.event", []) is False

    def test_malformed_non_list_falls_back_to_firehose(self) -> None:
        """A corrupted row (dict instead of list) shouldn't crash
        the worker. Operator notices the misconfiguration via
        unexpected SIEM events rather than a silent drop."""
        assert matches_filter("any.event", {"prefix": "admin."}) is True  # type: ignore[arg-type]

    def test_prefix_match(self) -> None:
        assert matches_filter("admin.gdpr.export", ["admin."]) is True
        assert matches_filter("admin", ["admin."]) is False
        assert matches_filter("auth.failed_login", ["admin.", "auth."]) is True

    def test_no_match(self) -> None:
        assert matches_filter("api.request", ["admin.", "dlp."]) is False

    def test_malformed_entries_skipped(self) -> None:
        """A hand-edited row with non-string entries must NOT crash
        the worker. Skip the bad entries and evaluate the rest."""
        assert (
            matches_filter("admin.x", [None, 42, "admin."]) is True  # type: ignore[list-item]
        )


# ---------------------------------------------------------------------------
# Worker delivery
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _wipe_destinations(db_session: Session):
    from sqlalchemy import text

    db_session.execute(text("DELETE FROM audit_destinations"))
    db_session.commit()


def _seed_destination(
    db_session: Session,
    *,
    kind: str = KIND_GENERIC,
    event_filter: list | None = None,
    auth_header_name: str | None = None,
    auth_header_value_plain: str | None = None,
    enabled: bool = True,
) -> AuditDestination:
    from backend.core.connectors.security.crypto import encrypt_string

    encrypted = encrypt_string(auth_header_value_plain) if auth_header_value_plain else None
    dest = AuditDestination(
        id=uuid.uuid4(),
        name=f"{kind}-test",
        url="https://siem.example.com/ingest",
        hmac_secret="x" * 32,
        enabled=enabled,
        kind=kind,
        event_filter=event_filter,
        auth_header_name=auth_header_name,
        auth_header_value=encrypted,
    )
    db_session.add(dest)
    db_session.commit()
    db_session.refresh(dest)
    return dest


def _seed_audit_event(db_session: Session, *, event_type: str = "admin.test") -> AuditLog:
    """Insert an audit_log row via record_event so the chain
    hashes land correctly. The row_hash + prev_hash columns are
    NOT NULL — manual INSERTs would violate the constraint."""
    from sqlalchemy import select as sa_select

    from backend.core.ops.audit_log import record_event

    record_event(
        session=db_session,
        event_type=event_type,
        actor_email="worker-test@example.com",
        details={"note": "siem worker test"},
    )
    # record_event commits internally; pull the most recent row
    # by event_type.
    return db_session.execute(
        sa_select(AuditLog)
        .where(AuditLog.event_type == event_type)
        .order_by(AuditLog.created_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).scalar_one()


class TestWorkerDelivery:
    def test_filter_skips_non_matching(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A destination scoped to ``["admin."]`` must NOT receive
        an ``api.request`` event — verifies prefix filter integration
        on the worker path."""
        import backend.workers.audit.streaming as audit_streaming

        monkeypatch.setattr(audit_streaming, "_get_engine", lambda: db_session.bind)
        dest = _seed_destination(db_session, event_filter=["admin.", "auth."])
        event = _seed_audit_event(db_session, event_type="api.request")

        with patch.object(audit_streaming, "_deliver_to_destination") as mock_deliver:
            audit_streaming.deliver_event(str(event.id))

        mock_deliver.assert_not_called()
        # Still a destination row but no delivery happened.
        db_session.refresh(dest)
        assert dest.last_delivery_at is None

    def test_business_plan_blocks_delivery_to_leftover_destinations(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A destination row created before a plan change must not keep
        streaming events out of a Business deployment."""
        import backend.workers.audit.streaming as audit_streaming
        from backend.config import settings

        monkeypatch.setattr(audit_streaming, "_get_engine", lambda: db_session.bind)
        monkeypatch.setattr(settings, "deployment_plan", "business")
        _seed_destination(db_session, event_filter=["admin."])
        event = _seed_audit_event(db_session, event_type="admin.gdpr.export")

        with patch.object(audit_streaming, "_deliver_to_destination") as mock_deliver:
            audit_streaming.deliver_event(str(event.id))

        mock_deliver.assert_not_called()

    def test_matching_event_dispatched(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.workers.audit.streaming as audit_streaming

        monkeypatch.setattr(audit_streaming, "_get_engine", lambda: db_session.bind)
        _seed_destination(db_session, event_filter=["admin."])
        event = _seed_audit_event(db_session, event_type="admin.gdpr.export")

        with patch.object(audit_streaming, "_deliver_to_destination") as mock_deliver:
            audit_streaming.deliver_event(str(event.id))

        mock_deliver.assert_called_once()

    def test_splunk_hec_delivery_uses_format_and_auth_header(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """End-to-end: a splunk_hec destination with an auth header
        should POST a Splunk-shaped envelope with an Authorization
        header containing the decrypted token. The HMAC sig must
        NOT be on the request (HMAC is generic-kind only)."""
        import backend.workers.audit.streaming as audit_streaming

        monkeypatch.setattr(audit_streaming, "_get_engine", lambda: db_session.bind)
        _seed_destination(
            db_session,
            kind=KIND_SPLUNK_HEC,
            auth_header_name="Authorization",
            auth_header_value_plain="Splunk hec-token-1234",
        )
        event = _seed_audit_event(db_session, event_type="admin.gdpr.export")

        captured = {}

        def post(url, body, headers):
            captured["url"] = url
            captured["body"] = body
            captured["headers"] = headers
            return 200, "ok"

        monkeypatch.setattr(audit_streaming, "_post", post)
        audit_streaming.deliver_event(str(event.id))

        # Splunk HEC envelope.
        decoded = json.loads(captured["body"])
        assert decoded["sourcetype"] == "lodge:audit"
        assert decoded["event"]["event_type"] == "admin.gdpr.export"
        # Auth header decrypted and present.
        assert captured["headers"]["Authorization"] == "Splunk hec-token-1234"
        # No HMAC sig for SIEM kinds.
        assert "X-Lodge-Signature" not in captured["headers"]

    def test_generic_kind_keeps_hmac_signature(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.workers.audit.streaming as audit_streaming

        monkeypatch.setattr(audit_streaming, "_get_engine", lambda: db_session.bind)
        _seed_destination(db_session, kind=KIND_GENERIC)
        event = _seed_audit_event(db_session)

        captured = {}

        def post(url, body, headers):
            captured["headers"] = headers
            return 204, ""

        monkeypatch.setattr(audit_streaming, "_post", post)
        audit_streaming.deliver_event(str(event.id))

        # Generic kind retains HMAC signing.
        assert "X-Lodge-Signature" in captured["headers"]

    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:8000/internal",
            "http://169.254.169.254/metadata/identity/oauth2/token",
            "http://10.0.2.7/lodge-objects",
        ],
    )
    def test_a_private_destination_is_refused_before_any_request(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch, url: str
    ) -> None:
        import backend.workers.audit.streaming as audit_streaming

        monkeypatch.setattr(audit_streaming, "_get_engine", lambda: db_session.bind)
        dest = _seed_destination(db_session)
        dest.url = url
        db_session.add(dest)
        db_session.commit()
        event = _seed_audit_event(db_session)

        audit_streaming.deliver_event(str(event.id))

        db_session.refresh(dest)
        assert dest.last_delivery_status == "failure"
        assert dest.last_delivery_http_code is None
        assert dest.last_error is not None and dest.last_error.startswith("refused")

    def test_a_redirected_delivery_is_refused_not_replayed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import lodge_egress
        from lodge_egress import _guard

        import backend.workers.audit.streaming as audit_streaming

        sent = []

        class _Stream:
            def get_extra_info(self, name):
                return ("93.184.216.34", 443)

        class _Response:
            is_redirect = True
            headers = {"location": "https://elsewhere.example.com/ingest"}
            extensions = {"network_stream": _Stream()}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        class _Client:
            def stream(self, method, url, headers=None, content=None):
                sent.append(url)
                return _Response()

        class _ClientContext:
            def __enter__(self):
                return _Client()

            def __exit__(self, *_args):
                return False

        monkeypatch.setattr(_guard, "_fetch_client", lambda **_: _ClientContext())
        monkeypatch.setattr(audit_streaming, "is_public_http_url", lambda _url: True)

        with pytest.raises(lodge_egress.EgressError):
            audit_streaming._post("https://siem.example.com/ingest", b"{}", {})
        assert sent == ["https://siem.example.com/ingest"]


# ---------------------------------------------------------------------------
# Admin CRUD
# ---------------------------------------------------------------------------


class TestAdminCrud:
    def test_business_plan_refuses_every_route(self, admin_client: TestClient, monkeypatch) -> None:
        from backend.config import settings

        monkeypatch.setattr(settings, "deployment_plan", "business")

        assert admin_client.get("/api/admin/audit-destinations").status_code == 403
        res = admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "blocked",
                "url": "https://siem.example.com/collector",
                "hmac_secret": "x" * 32,
            },
        )
        assert res.status_code == 403
        assert "Enterprise" in res.json()["detail"]

    def test_create_with_kind_and_filter(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        res = admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "splunk-prod",
                "url": "https://splunk.example.com/services/collector",
                "hmac_secret": "x" * 32,
                "kind": "splunk_hec",
                "event_filter": ["admin.", "auth.", "dlp."],
                "auth_header_name": "Authorization",
                "auth_header_value": "Splunk abc123",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["kind"] == "splunk_hec"
        assert body["event_filter"] == ["admin.", "auth.", "dlp."]
        assert body["auth_header_name"] == "Authorization"
        assert body["auth_header_set"] is True
        # Plaintext is NEVER returned.
        assert "auth_header_value" not in body

        # And the value at rest is encrypted.
        from sqlalchemy import select as sa_select

        row = db_session.execute(
            sa_select(AuditDestination).where(AuditDestination.name == "splunk-prod")
        ).scalar_one()
        assert row.auth_header_value != "Splunk abc123"
        assert decrypt_string(row.auth_header_value) == "Splunk abc123"

    def test_create_rejects_invalid_kind(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "bad",
                "url": "https://x.example.com",
                "hmac_secret": "x" * 32,
                "kind": "splunk_v9_xyz",
            },
        )
        assert res.status_code == 400
        assert "kind must be one of" in res.text

    def test_create_rejects_bad_auth_header_name(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "bad-header",
                "url": "https://x.example.com",
                "hmac_secret": "x" * 32,
                "auth_header_name": "X-Bad: Header\r\nInjected",
            },
        )
        assert res.status_code == 400

    def test_create_rejects_non_string_filter_entries(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "bad-filter",
                "url": "https://x.example.com",
                "hmac_secret": "x" * 32,
                "event_filter": ["admin.", 42],
            },
        )
        # Pydantic typing rejects 42 as a non-string list entry first.
        assert res.status_code in (400, 422)

    def test_update_clears_auth_header(self, admin_client: TestClient, db_session: Session) -> None:
        # Create with an auth header.
        res = admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "rotate-test",
                "url": "https://x.example.com",
                "hmac_secret": "x" * 32,
                "auth_header_name": "Authorization",
                "auth_header_value": "Bearer original",
            },
        )
        assert res.status_code == 201
        dest_id = res.json()["id"]

        # Clear it (rotation back to no-auth).
        res2 = admin_client.patch(
            f"/api/admin/audit-destinations/{dest_id}",
            json={"auth_header_value": ""},
        )
        assert res2.status_code == 200
        body2 = res2.json()
        assert body2["auth_header_set"] is False

    def test_update_can_clear_event_filter_and_auth_header_name(
        self, admin_client: TestClient
    ) -> None:
        res = admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "filter-clear-test",
                "url": "https://x.example.com",
                "hmac_secret": "x" * 32,
                "event_filter": ["admin.", "auth."],
                "auth_header_name": "Authorization",
                "auth_header_value": "Bearer original",
            },
        )
        assert res.status_code == 201
        dest_id = res.json()["id"]

        res2 = admin_client.patch(
            f"/api/admin/audit-destinations/{dest_id}",
            json={
                "event_filter": None,
                "auth_header_name": None,
                "auth_header_value": "",
            },
        )
        assert res2.status_code == 200
        body2 = res2.json()
        assert body2["event_filter"] is None
        assert body2["auth_header_name"] is None
        assert body2["auth_header_set"] is False

    def test_list_omits_auth_header_value(self, admin_client: TestClient) -> None:
        admin_client.post(
            "/api/admin/audit-destinations",
            json={
                "name": "siem-list-test",
                "url": "https://x.example.com",
                "hmac_secret": "x" * 32,
                "auth_header_name": "Authorization",
                "auth_header_value": "Bearer secret-token-leaks-must-not",
            },
        )
        res = admin_client.get("/api/admin/audit-destinations")
        assert res.status_code == 200
        rows = res.json()
        # Plaintext token must not appear anywhere in the listing.
        assert "secret-token-leaks-must-not" not in res.text
        for row in rows:
            assert "auth_header_value" not in row
