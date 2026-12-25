"""A self-serve signup keeps the first link that brought it, and never fails over it."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.api.self_serve import SignupRequest
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.public_app_badges import PublicAppBadge
from backend.modules.public_apps.badge import (
    ensure_badge,
    is_referral_code,
    new_referral_code,
    resolve_referral_code,
    set_badge,
)
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION, create_or_refresh_signup
from backend.modules.tenants.self_serve_attribution import SignupAttribution
from backend.tests.support.analytics import RecordedAnalytics
from backend.tests.support.self_serve_signup import configure_self_serve_signup

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]

_VISITOR = "a0000101-0000-7000-9000-000000000101"


def _app(session: Session, project: Project) -> AppWorkspace:
    workspace = AppWorkspace(tenant_id=project.tenant_id, project_id=project.id, name="Roster")
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


def _signup(session: Session, attribution: dict[str, Any] | None, **extra: Any) -> SelfServeSignup:
    parsed = SignupRequest.model_validate(
        {
            "display_name": "Alex Morgan",
            "email": extra.pop("email", "alex@northstar.example"),
            "terms_version": CURRENT_TERMS_VERSION,
            "attribution": attribution,
        }
    )
    row, _ = create_or_refresh_signup(
        session,
        email=parsed.email,
        display_name=parsed.display_name,
        intended_workflow=parsed.intended_workflow,
        terms_version=parsed.terms_version,
        posthog_distinct_id=extra.pop("posthog_distinct_id", None),
        attribution=parsed.attribution,
    )
    return row


def test_referral_codes_are_opaque_random_and_well_formed() -> None:
    codes = {new_referral_code() for _ in range(200)}

    assert len(codes) == 200
    assert all(re.fullmatch(r"lr_[0-9a-f]{16}", code) for code in codes)
    assert all(is_referral_code(code) for code in codes)
    assert not is_referral_code("lr_ABCDEF0123456789")
    assert not is_referral_code("lr_0123")
    assert not is_referral_code("northstar-roster")


def test_an_app_keeps_one_code_and_it_resolves_to_the_org_and_app(
    db_session: Session, project: Project
) -> None:
    workspace = _app(db_session, project)

    first = ensure_badge(db_session, workspace)
    again = ensure_badge(db_session, workspace)
    hidden = set_badge(db_session, workspace, shown=False)
    db_session.commit()

    assert first.referral_code == again.referral_code == hidden.referral_code
    assert hidden.shown is False
    source = resolve_referral_code(db_session, first.referral_code)
    assert source is not None
    assert (source.tenant_id, source.app_workspace_id) == (project.tenant_id, workspace.id)


@pytest.mark.parametrize("code", ["lr_0000000000000000", "lr_bad", "", "' or 1=1 --"])
def test_unknown_or_malformed_codes_resolve_to_nothing(db_session: Session, code: str) -> None:
    assert resolve_referral_code(db_session, code) is None


def test_a_signup_from_a_badge_stores_the_referring_org_app_and_first_touch(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    recorded_analytics: RecordedAnalytics,
) -> None:
    configure_self_serve_signup(monkeypatch)
    workspace = _app(db_session, project)
    code = ensure_badge(db_session, workspace).referral_code
    db_session.commit()
    touched = datetime.now(timezone.utc) - timedelta(days=3)

    row = _signup(
        db_session,
        {
            "ref": code,
            "utm_source": "built_with_lodge",
            "utm_medium": "app_badge",
            "utm_campaign": str(workspace.id),
            "first_touch_at": touched.isoformat(),
        },
        posthog_distinct_id=_VISITOR,
    )

    assert (row.referral_code, row.referral_status) == (code, "resolved")
    assert (row.referral_tenant_id, row.referral_app_workspace_id) == (
        project.tenant_id,
        workspace.id,
    )
    assert (row.utm_source, row.utm_medium, row.utm_campaign) == (
        "built_with_lodge",
        "app_badge",
        str(workspace.id),
    )
    assert row.first_touch_at == touched
    (event,) = recorded_analytics.named("referral_signup_requested")
    assert event["distinct_id"] == _VISITOR
    assert event["properties"]["referral_status"] == "resolved"
    assert event["properties"]["referral_app_workspace_id"] == str(workspace.id)
    assert event["properties"]["utm_campaign"] == str(workspace.id)


@pytest.mark.parametrize(
    ("ref", "stored"),
    [("lr_0000000000000000", "lr_0000000000000000"), ("not a code <script>", None)],
)
def test_an_unknown_or_malformed_code_still_signs_up_as_unresolved(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, ref: str, stored: str | None
) -> None:
    configure_self_serve_signup(monkeypatch)

    row = _signup(db_session, {"ref": ref, "utm_source": "built_with_lodge"})

    assert (row.referral_code, row.referral_status) == (stored, "unresolved")
    assert row.referral_tenant_id is None and row.referral_app_workspace_id is None
    assert row.utm_source == "built_with_lodge"


def test_a_signup_without_attribution_stores_none(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    recorded_analytics: RecordedAnalytics,
) -> None:
    configure_self_serve_signup(monkeypatch)

    row = _signup(db_session, None)

    assert row.referral_status is None and row.referral_code is None
    assert (row.utm_source, row.utm_medium, row.utm_campaign, row.first_touch_at) == (
        None,
        None,
        None,
        None,
    )
    assert recorded_analytics.named("referral_signup_requested") == []
    assert len(recorded_analytics.named("signup_requested")) == 1


def test_a_resubmission_keeps_the_first_touch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)
    workspace = _app(db_session, project)
    code = ensure_badge(db_session, workspace).referral_code
    db_session.commit()
    _signup(db_session, {"ref": code, "utm_source": "built_with_lodge"})

    row = _signup(db_session, {"utm_source": "newsletter"})

    assert (row.referral_status, row.referral_code, row.utm_source) == (
        "resolved",
        code,
        "built_with_lodge",
    )


@pytest.mark.parametrize(
    "attribution",
    [
        "lr_0000000000000000",
        ["ref"],
        {"ref": 12, "utm_source": {"nested": True}},
        {"utm_source": "x" * 129, "utm_medium": "line\nbreak"},
        {"first_touch_at": "yesterday"},
    ],
)
def test_malformed_attribution_never_refuses_the_request(attribution: Any) -> None:
    request = SignupRequest.model_validate(
        {
            "display_name": "Alex Morgan",
            "email": "alex@northstar.example",
            "terms_version": CURRENT_TERMS_VERSION,
            "attribution": attribution,
        }
    )

    assert request.attribution is None or isinstance(request.attribution, SignupAttribution)
    if request.attribution is not None:
        assert request.attribution.utm_source is None
        assert request.attribution.utm_medium is None
        assert request.attribution.first_touch_at is None


def test_a_first_touch_outside_the_kept_window_is_not_trusted(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_self_serve_signup(monkeypatch)
    future = datetime.now(timezone.utc) + timedelta(days=2)

    row = _signup(db_session, {"utm_source": "built_with_lodge", "first_touch_at": future})

    assert row.utm_source == "built_with_lodge" and row.first_touch_at is None


def test_badges_table_refuses_a_code_that_is_not_opaque(
    db_session: Session, project: Project
) -> None:
    workspace = _app(db_session, project)
    db_session.add(
        PublicAppBadge(
            tenant_id=project.tenant_id,
            app_workspace_id=workspace.id,
            referral_code="northstar",
        )
    )

    with pytest.raises(IntegrityError, match="ck_public_app_badges_referral_code"):
        db_session.commit()
    db_session.rollback()
