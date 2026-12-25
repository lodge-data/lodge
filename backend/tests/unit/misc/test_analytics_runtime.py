"""Server analytics: off by default, sent after commit, first-time once, failures reported."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.sessions import record_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.usage.analytics_milestones import AnalyticsMilestone
from backend.modules.analytics import client, events
from backend.modules.analytics.bus_subscriber import handle_domain_event
from backend.modules.analytics.middleware import AnalyticsErrorMiddleware, AnalyticsWorkerMiddleware
from backend.modules.events.bus import build_domain_event, publish_and_persist, subscription
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.analytics import RecordedAnalytics

pytestmark = pytest.mark.unit

_TENANT = DEFAULT_TEST_TENANT_ID


def test_analytics_is_off_without_a_key() -> None:
    assert client.get_client() is None
    events.ai_refused(tenant_id=_TENANT, reason="tenant_budget")
    events.job_failed(
        tenant_id=_TENANT,
        job_type="ingest",
        exception_type="ValueError",
        attempt=1,
        will_retry=True,
    )


def test_session_bound_events_send_after_commit_and_drop_on_rollback(
    db_session: Session, recorded_analytics: RecordedAnalytics
) -> None:
    invoice_id = uuid.uuid4()
    events.invoice_finalized(
        tenant_id=_TENANT, invoice_id=invoice_id, amount_microusd=1_250_000, session=db_session
    )
    assert recorded_analytics.named("invoice_finalized") == []

    db_session.commit()
    (sent,) = recorded_analytics.named("invoice_finalized")
    assert sent["distinct_id"] == f"tenant_{_TENANT}"
    assert sent["properties"]["invoice_id"] == str(invoice_id)
    assert sent["properties"]["amount_microusd"] == 1_250_000
    assert sent["properties"]["$process_person_profile"] is False
    assert sent["properties"]["$groups"] == {"tenant": str(_TENANT)}

    db_session.add(User(email="rolled@back.example", display_name="Rolled", tenant_id=_TENANT))
    db_session.flush()
    events.billing_restored(tenant_id=_TENANT, session=db_session)
    db_session.rollback()
    db_session.commit()
    assert recorded_analytics.named("billing_restored") == []


def test_savepoints_neither_send_early_nor_keep_rolled_back_events(
    db_session: Session, recorded_analytics: RecordedAnalytics
) -> None:
    released, rolled_back = uuid.uuid4(), uuid.uuid4()
    with db_session.begin_nested():
        events.invoice_paid(
            tenant_id=_TENANT, invoice_id=released, amount_microusd=1, session=db_session
        )
    assert recorded_analytics.named("invoice_paid") == []

    with pytest.raises(RuntimeError), db_session.begin_nested():
        events.invoice_paid(
            tenant_id=_TENANT, invoice_id=rolled_back, amount_microusd=1, session=db_session
        )
        raise RuntimeError("handler failed")
    db_session.commit()

    sent = [m["properties"]["invoice_id"] for m in recorded_analytics.named("invoice_paid")]
    assert sent == [str(released)]


def test_first_time_milestone_is_reported_once_per_tenant(
    db_session: Session, recorded_analytics: RecordedAnalytics
) -> None:
    project_id = uuid.uuid4()
    for _ in range(2):
        events.data_added(tenant_id=_TENANT, project_id=project_id, asset_kind="document")

    (sent,) = recorded_analytics.named("first_data_added")
    assert sent["properties"]["asset_kind"] == "document"
    with tenant_scope(_TENANT):
        rows = db_session.exec(
            select(AnalyticsMilestone).where(AnalyticsMilestone.subject_id == _TENANT)
        ).all()
    assert [row.milestone for row in rows] == ["first_data_added"]


def test_domain_event_becomes_a_milestone_only_after_its_transaction_commits(
    db_session: Session, recorded_analytics: RecordedAnalytics, project
) -> None:
    project_id = project.id
    with subscription(handle_domain_event), tenant_scope(_TENANT):
        publish_and_persist(
            db_session,
            build_domain_event(
                verb="entity.resolution.run.completed",
                tenant_id=_TENANT,
                project_id=project_id,
                payload={"entity_name": "Acme Corp"},
            ),
        )
        assert recorded_analytics.named("first_entities_resolved") == []
        db_session.commit()

    (sent,) = recorded_analytics.named("first_entities_resolved")
    assert sent["properties"]["project_id"] == str(project_id)
    assert "Acme" not in repr(sent)


def test_rolled_back_domain_event_reports_nothing(
    db_session: Session, recorded_analytics: RecordedAnalytics
) -> None:
    with subscription(handle_domain_event), tenant_scope(_TENANT):
        publish_and_persist(
            db_session,
            build_domain_event(
                verb="datatable.materialized",
                tenant_id=_TENANT,
                asset_kind="datatable",
                asset_id=uuid.uuid4(),
                payload={},
            ),
        )
        db_session.rollback()
    assert recorded_analytics.named("first_data_added") == []


def test_first_sign_in_is_reported_once_per_user(
    db_session: Session, recorded_analytics: RecordedAnalytics
) -> None:
    user = User(email="first@login.example", display_name="First", tenant_id=_TENANT)
    db_session.add(user)
    db_session.commit()

    for token in ("refresh-a", "refresh-b"):
        record_session(
            db_session,
            user_id=user.id,
            refresh_token=token,
            user_agent=None,
            ip_address=None,
            auth_method="password",
        )
    record_session(
        db_session,
        user_id=user.id,
        refresh_token="refresh-c",
        user_agent=None,
        ip_address=None,
        auth_method="refresh",
    )

    (sent,) = recorded_analytics.named("first_login")
    assert sent["distinct_id"] == str(user.id)
    assert sent["properties"]["auth_method"] == "password"


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/api/projects/{project_id}/boom")
    def boom(project_id: str) -> None:
        raise RuntimeError("row for Acme Corp failed")

    @app.get("/api/busy")
    def busy() -> PlainTextResponse:
        return PlainTextResponse("busy", status_code=503)

    @app.get("/api/fine")
    def fine() -> PlainTextResponse:
        return PlainTextResponse("ok")

    app.add_middleware(AnalyticsErrorMiddleware)
    return app


def test_api_errors_report_the_route_template_not_the_path(
    recorded_analytics: RecordedAnalytics,
) -> None:
    with TestClient(_app(), raise_server_exceptions=False) as test_client:
        assert test_client.get(f"/api/projects/{uuid.uuid4()}/boom?q=acme").status_code == 500
        assert test_client.get("/api/busy").status_code == 503
        assert test_client.get("/api/fine").status_code == 200

    routes = [message["properties"]["route"] for message in recorded_analytics.named("api_error")]
    assert routes == ["/api/projects/{project_id}/boom", "/api/busy"]
    first = recorded_analytics.named("api_error")[0]["properties"]
    assert first["status_code"] == 500
    assert first["exception_type"] == "RuntimeError"
    (exception,) = recorded_analytics.named("$exception")
    assert "Acme" not in repr(exception["properties"]["$exception_list"][0]["value"])


def test_failed_job_reports_type_attempt_and_retry(recorded_analytics: RecordedAnalytics) -> None:
    message = SimpleNamespace(
        actor_name="ingest_document",
        options={"tenant_id": str(_TENANT), "retries": 2},
        failed=False,
    )
    middleware = AnalyticsWorkerMiddleware()

    middleware.after_process_message(None, message, exception=ValueError("Acme"))
    message.failed = True
    middleware.after_process_message(None, message, exception=ValueError("Acme"))
    middleware.after_process_message(None, message, result="ok")

    failures = recorded_analytics.named("job_failed")
    assert [failure["properties"]["will_retry"] for failure in failures] == [True, False]
    assert failures[0]["properties"]["job_type"] == "ingest_document"
    assert failures[0]["properties"]["attempt"] == 2
    assert failures[0]["properties"]["$groups"] == {"tenant": str(_TENANT)}
    assert len(recorded_analytics.named("$exception")) == 2
