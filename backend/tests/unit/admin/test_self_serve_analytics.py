"""The self-serve funnel joins the landing visitor to the user it becomes."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.api.self_serve import SignupRequest
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION, create_or_refresh_signup
from backend.modules.tenants.self_serve_provision import complete_email_signup
from backend.tests.support.analytics import RecordedAnalytics
from backend.tests.support.self_serve_signup import (
    configure_self_serve_signup,
    seed_free_ai_models,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]

_VISITOR = "a0000101-0000-7000-9000-000000000101"


def _configure(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)


def _signup_request(**overrides: object) -> SignupRequest:
    fields: dict[str, object] = {
        "display_name": "Alex Morgan",
        "email": "alex@northstar.example",
        "terms_version": CURRENT_TERMS_VERSION,
    }
    return SignupRequest.model_validate({**fields, **overrides})


def test_signup_request_keeps_a_uuid_visitor_id_and_ignores_anything_else() -> None:
    assert _signup_request(posthog_distinct_id=_VISITOR.upper()).posthog_distinct_id == _VISITOR
    assert _signup_request(posthog_distinct_id="alex@northstar.example").posthog_distinct_id is None
    assert _signup_request().posthog_distinct_id is None


def test_funnel_runs_from_landing_visitor_to_provisioned_user(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
    recorded_analytics: RecordedAnalytics,
) -> None:
    _configure(monkeypatch)
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)
    seed_free_ai_models(db_session, monkeypatch)

    row, token = create_or_refresh_signup(
        db_session,
        email="alex@northstar.example",
        display_name="Alex Morgan",
        intended_workflow="Monitor supplier delays and produce a daily exception briefing.",
        terms_version=CURRENT_TERMS_VERSION,
        posthog_distinct_id=_VISITOR,
        plan="free",
    )
    assert row.posthog_distinct_id == _VISITOR
    user = complete_email_signup(
        db_session, token=token, password="correct horse battery", display_name=None
    ).user

    (requested,) = recorded_analytics.named("signup_requested")
    (verified,) = recorded_analytics.named("signup_email_verified")
    assert requested["distinct_id"] == verified["distinct_id"] == _VISITOR
    assert requested["properties"]["signup_id"] == str(row.id)
    (alias,) = recorded_analytics.named("$create_alias")
    # alias(previous_id=visitor, distinct_id=user): the visitor's person
    # absorbs the new user id, so landing events and app events are one person.
    assert alias["distinct_id"] == _VISITOR
    assert alias["properties"]["alias"] == str(user.id)
    (group,) = recorded_analytics.named("$groupidentify")
    assert group["properties"]["$group_key"] == str(user.tenant_id)
    assert group["properties"]["$group_set"] == {"plan": "free", "self_serve": True}
    (provisioned,) = recorded_analytics.named("workspace_provisioned")
    assert provisioned["distinct_id"] == str(user.id)
    assert provisioned["properties"]["$groups"] == {"tenant": str(user.tenant_id)}
    sent = repr(list(recorded_analytics))
    for private in ("northstar", "alex@", "Alex Morgan", "supplier", "correct horse"):
        assert private not in sent


def test_signup_without_a_visitor_id_is_tracked_by_signup_id(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    recorded_analytics: RecordedAnalytics,
) -> None:
    _configure(monkeypatch)

    row, _ = create_or_refresh_signup(
        db_session,
        email="sam@harbor.example",
        display_name="Sam",
        intended_workflow="Track harbor arrivals against berth schedules every day.",
        terms_version=CURRENT_TERMS_VERSION,
    )

    (requested,) = recorded_analytics.named("signup_requested")
    assert requested["distinct_id"] == str(row.id)
    assert uuid.UUID(requested["distinct_id"])


def test_the_template_a_signup_starts_from_is_on_its_funnel_event(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    recorded_analytics: RecordedAnalytics,
) -> None:
    _configure(monkeypatch)
    monkeypatch.setattr(
        "backend.modules.tenants.self_serve_use_cases.validate_use_case_choice",
        lambda _session, key: key,
    )

    create_or_refresh_signup(
        db_session,
        email="jo@harbor.example",
        display_name="Jo",
        intended_workflow="Track every open deal and the follow-up each one needs.",
        terms_version=CURRENT_TERMS_VERSION,
        starting_use_case="pipeline-crm",
    )

    (requested,) = recorded_analytics.named("signup_requested")
    assert requested["properties"]["starting_use_case"] == "pipeline-crm"
