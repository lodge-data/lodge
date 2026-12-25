"""Integration tests for inbound OpenLineage consumption."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.deps import require_tenant_context, set_session_factory
from backend.api.integrations.openlineage import admin_router, ingest_router
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.assets.external_lineage_events import ExternalLineageEvent
from backend.modules.interop.openlineage_inbound import (
    DuplicateEventError,
    InvalidEventError,
    ingest,
    list_events,
    validate_event,
)

pytestmark = pytest.mark.integration

TENANT_ID = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(
    authed_user: User,
    *,
    is_admin: bool = True,
    tenant_id: uuid.UUID | None = TENANT_ID,
) -> FastAPI:
    app = FastAPI()
    app.include_router(ingest_router, prefix="/api")
    app.include_router(admin_router, prefix="/api")
    from backend.api.auth import get_current_user, require_admin

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    app.dependency_overrides[require_admin] = _stub_user
    if tenant_id is not None:
        app.dependency_overrides[require_tenant_context] = lambda: tenant_id
    return app


def _valid_event(
    *,
    run_id: str = "11111111-1111-1111-1111-111111111111",
    event_type: str = "COMPLETE",
    event_time: str = "2026-04-28T12:00:00Z",
    namespace: str = "spark://acme",
    job_name: str = "extract_orders",
    producer: str = "https://github.com/openlineage/spark",
) -> dict:
    return {
        "eventType": event_type,
        "eventTime": event_time,
        "producer": producer,
        "schemaURL": "https://openlineage.io/spec/1-0-5/OpenLineage.json",
        "run": {"runId": run_id},
        "job": {"namespace": namespace, "name": job_name},
        "inputs": [],
        "outputs": [],
    }


def _all_rows(db_session: Session) -> list[ExternalLineageEvent]:
    return list(db_session.scalars(select(ExternalLineageEvent)))


# ---------------------------------------------------------------------------
# validate_event — pure function
# ---------------------------------------------------------------------------


class TestValidateEvent:
    def test_happy_path_returns_extracted_fields(self) -> None:
        event = _valid_event()
        run_id, et, time_, ns, name, producer = validate_event(event)
        assert run_id == "11111111-1111-1111-1111-111111111111"
        assert et == "COMPLETE"
        assert time_.year == 2026
        assert ns == "spark://acme"
        assert name == "extract_orders"
        assert producer.startswith("https://github.com")

    def test_missing_run_id(self) -> None:
        event = _valid_event()
        del event["run"]
        with pytest.raises(InvalidEventError, match="run"):
            validate_event(event)

    def test_invalid_event_type(self) -> None:
        event = _valid_event(event_type="UNKNOWN")
        with pytest.raises(InvalidEventError, match="eventType"):
            validate_event(event)

    def test_event_time_naive_rejected(self) -> None:
        # Spec mandates timezone designator; naive datetimes
        # would otherwise be silently coerced and could come
        # from a misconfigured producer.
        event = _valid_event(event_time="2026-04-28T12:00:00")
        with pytest.raises(InvalidEventError, match="timezone"):
            validate_event(event)

    def test_event_time_iso_with_offset(self) -> None:
        # Some producers use +00:00 instead of Z.
        event = _valid_event(event_time="2026-04-28T12:00:00+00:00")
        _, _, time_, _, _, _ = validate_event(event)
        assert time_.year == 2026

    def test_oversized_run_id_rejected(self) -> None:
        event = _valid_event(run_id="x" * 100)
        with pytest.raises(InvalidEventError, match="64 chars"):
            validate_event(event)

    def test_empty_namespace_rejected(self) -> None:
        event = _valid_event(namespace="")
        with pytest.raises(InvalidEventError, match="namespace"):
            validate_event(event)

    def test_oversized_job_name_rejected(self) -> None:
        event = _valid_event(job_name="x" * 600)
        with pytest.raises(InvalidEventError, match="512"):
            validate_event(event)


# ---------------------------------------------------------------------------
# ingest — service layer
# ---------------------------------------------------------------------------


class TestIngest:
    def test_creates_row(self, db_session: Session) -> None:
        result = ingest(
            db_session,
            tenant_id=TENANT_ID,
            event=_valid_event(),
        )
        db_session.commit()
        assert result.created is True
        rows = _all_rows(db_session)
        assert len(rows) == 1
        assert rows[0].run_id == "11111111-1111-1111-1111-111111111111"

    def test_idempotent_retry(self, db_session: Session) -> None:
        # Same run_id + event_type → second insert collapses.
        first = ingest(db_session, tenant_id=TENANT_ID, event=_valid_event())
        db_session.commit()
        second = ingest(db_session, tenant_id=TENANT_ID, event=_valid_event())
        db_session.commit()
        assert first.created is True
        assert second.created is False
        assert second.event_id == first.event_id

    def test_different_event_type_creates_distinct_row(self, db_session: Session) -> None:
        # START + COMPLETE for the same run are TWO rows per spec.
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(event_type="START"))
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(event_type="COMPLETE"))
        db_session.commit()
        rows = _all_rows(db_session)
        assert len(rows) == 2

    def test_per_tenant_uniqueness(self, db_session: Session) -> None:
        # Same run + event in DIFFERENT tenants → two rows, no collision.
        a = uuid.uuid4()
        b = uuid.uuid4()
        ingest(db_session, tenant_id=a, event=_valid_event())
        ingest(db_session, tenant_id=b, event=_valid_event())
        db_session.commit()
        rows = _all_rows(db_session)
        assert len(rows) == 2

    def test_invalid_event_raises(self, db_session: Session) -> None:
        with pytest.raises(InvalidEventError):
            ingest(db_session, tenant_id=TENANT_ID, event={"eventType": "BOGUS"})

    def test_tenant_context_required(self, db_session: Session) -> None:
        with pytest.raises(InvalidEventError, match="tenant context"):
            ingest(db_session, tenant_id=None, event=_valid_event())

    def test_oversize_event_rejected(self, db_session: Session) -> None:
        big = _valid_event()
        # Add a 2 MB filler key.
        big["padding"] = "X" * (2 * 1024 * 1024)
        with pytest.raises(InvalidEventError, match="bytes"):
            ingest(db_session, tenant_id=TENANT_ID, event=big)


# ---------------------------------------------------------------------------
# list_events
# ---------------------------------------------------------------------------


class TestListEvents:
    def test_filters_by_run_id(self, db_session: Session) -> None:
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(run_id="run-a"))
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(run_id="run-b"))
        db_session.commit()
        rows = list_events(db_session, tenant_id=TENANT_ID, run_id="run-a")
        assert {r.run_id for r in rows} == {"run-a"}

    def test_filters_by_namespace(self, db_session: Session) -> None:
        ingest(
            db_session,
            tenant_id=TENANT_ID,
            event=_valid_event(run_id="r1", namespace="spark://a"),
        )
        ingest(
            db_session,
            tenant_id=TENANT_ID,
            event=_valid_event(run_id="r2", namespace="dbt://b"),
        )
        db_session.commit()
        rows = list_events(db_session, tenant_id=TENANT_ID, job_namespace="spark://a")
        assert {r.run_id for r in rows} == {"r1"}

    def test_tenant_scoped(self, db_session: Session) -> None:
        a = uuid.uuid4()
        b = uuid.uuid4()
        ingest(db_session, tenant_id=a, event=_valid_event(run_id="a-only"))
        ingest(db_session, tenant_id=b, event=_valid_event(run_id="b-only"))
        db_session.commit()
        a_rows = list_events(db_session, tenant_id=a)
        assert {r.run_id for r in a_rows} == {"a-only"}

    def test_limit_clamped(self, db_session: Session) -> None:
        for n in range(5):
            ingest(
                db_session,
                tenant_id=TENANT_ID,
                event=_valid_event(run_id=f"r{n}", event_type="COMPLETE"),
            )
        db_session.commit()
        rows = list_events(db_session, tenant_id=TENANT_ID, limit=2)
        assert len(rows) == 2

    def test_newest_first(self, db_session: Session) -> None:
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(run_id="r1"))
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(run_id="r2"))
        db_session.commit()
        rows = list_events(db_session, tenant_id=TENANT_ID)
        # newest-first; r2 was inserted second so it's first.
        assert rows[0].run_id == "r2"

    def test_tenant_context_required(self, db_session: Session) -> None:
        with pytest.raises(ValueError, match="tenant context"):
            list_events(db_session, tenant_id=None)


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestIngestEndpoint:
    def test_post_event_200_then_idempotent_200(
        self, db_session: Session, admin_user: User
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/lineage/openlineage",
            json=_valid_event(),
        )
        assert res.status_code == 200
        body = res.json()
        assert body["created"] is True
        # Second post with the same event → idempotent.
        res2 = client.post(
            "/api/lineage/openlineage",
            json=_valid_event(),
        )
        assert res2.status_code == 200
        body2 = res2.json()
        assert body2["created"] is False
        assert body2["event_id"] == body["event_id"]

    def test_post_invalid_422(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/lineage/openlineage",
            json={"eventType": "BOGUS"},
        )
        assert res.status_code == 422

    def test_post_oversize_with_content_length_413(
        self, db_session: Session, admin_user: User
    ) -> None:
        # /simplify regression: explicitly set Content-Length so
        # we exercise the pre-parse fast-path deterministically
        # rather than relying on TestClient's header-injection.
        import json as _json

        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        big = _valid_event()
        big["padding"] = "X" * (2 * 1024 * 1024)
        body = _json.dumps(big).encode("utf-8")
        res = client.post(
            "/api/lineage/openlineage",
            content=body,
            headers={
                "content-type": "application/json",
                "content-length": str(len(body)),
            },
        )
        assert res.status_code == 413

    def test_post_oversize_falls_through_to_service_cap(
        self, db_session: Session, admin_user: User
    ) -> None:
        # /security regression: documents the layered defense.
        # The truly-DoS-proof guard is at the ASGI layer
        # (uvicorn / nginx). When the header check passes
        # (whether legitimately or via header omission), the
        # service-layer cap fires as 422 — NOT 200. This test
        # rules out the silent-success failure mode.
        import json as _json

        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        big = _valid_event()
        big["padding"] = "X" * (2 * 1024 * 1024)
        body = _json.dumps(big).encode("utf-8")
        res = client.post(
            "/api/lineage/openlineage",
            content=body,
            headers={"content-type": "application/json"},
        )
        # Either 413 (httpx auto-set Content-Length) or 422
        # (service-layer cap fires). Both are correct
        # layered-defense outcomes; 200 would be the bug.
        assert res.status_code in (413, 422)

    def test_post_without_tenant_context_400(
        self, db_session: Session, admin_user: User
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user, tenant_id=None))
        res = client.post(
            "/api/lineage/openlineage",
            json=_valid_event(),
        )
        assert res.status_code == 400


class TestAdminListEndpoint:
    def test_list_filters_pass_through(self, db_session: Session, admin_user: User) -> None:
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(run_id="r1"))
        ingest(db_session, tenant_id=TENANT_ID, event=_valid_event(run_id="r2"))
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/admin/lineage/openlineage",
            params={"run_id": "r1"},
        )
        assert res.status_code == 200
        body = res.json()
        assert {r["run_id"] for r in body} == {"r1"}

    def test_list_admin_invalid_limit_422(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/admin/lineage/openlineage",
            params={"limit": 9999},
        )
        # Pydantic le=500 cap.
        assert res.status_code == 422

    def test_cross_tenant_isolation(self, db_session: Session, admin_user: User) -> None:
        # Tenant A has events; admin scoped to Tenant B cannot see them.
        a = uuid.uuid4()
        b = uuid.uuid4()
        ingest(db_session, tenant_id=a, event=_valid_event(run_id="tenant-a-secret"))
        ingest(db_session, tenant_id=b, event=_valid_event(run_id="tenant-b-visible"))
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user, tenant_id=b))
        res = client.get("/api/admin/lineage/openlineage")
        body = res.json()
        run_ids = {r["run_id"] for r in body}
        assert "tenant-b-visible" in run_ids
        assert "tenant-a-secret" not in run_ids

    def test_list_without_tenant_context_400(
        self, db_session: Session, admin_user: User
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user, tenant_id=None))
        res = client.get("/api/admin/lineage/openlineage")
        assert res.status_code == 400


# Silence unused-import lint when test_idempotent_retry runs.
_ = DuplicateEventError
