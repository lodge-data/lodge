"""A published app's "Built with Lodge" badge: its code, its setting and its events."""

from __future__ import annotations

import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.public_apps import sign_in_page
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.modules.public_apps.badge import resolve_referral_code
from backend.tests.api.access.test_public_app_guests import _guest_link_app
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.analytics import RecordedAnalytics

pytestmark = pytest.mark.integration

_CODE = re.compile(r"lr_[0-9a-f]{16}")


def _badge_events_unlimited(monkeypatch: pytest.MonkeyPatch, counts: list[int]) -> None:
    class _Counts:
        def __init__(self, count: int) -> None:
            self.counts = [count]

    def _count(*_args: object, **_kwargs: object) -> _Counts:
        counts.append(len(counts) + 1)
        return _Counts(counts[-1])

    monkeypatch.setattr("backend.api.public_apps.badge.count_in_window", _count)


def test_publishing_gives_the_app_one_opaque_code_that_resolves_to_it(
    publisher: TestClient, visitor: TestClient, project: Project, db_session: Session
) -> None:
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]

    badge = visitor.get(f"/api/public-apps/{token}").json()["badge"]
    _publish(publisher, workspace)
    again = visitor.get(f"/api/public-apps/{token}").json()["badge"]

    assert _CODE.fullmatch(badge["referral_code"])
    assert badge == again
    assert badge["app_id"] == workspace["id"]
    assert project.name.lower() not in badge["referral_code"]
    source = resolve_referral_code(db_session, badge["referral_code"])
    assert source is not None
    assert (str(source.tenant_id), str(source.app_workspace_id)) == (
        str(project.tenant_id),
        workspace["id"],
    )


def test_managers_hide_the_badge_without_republishing_and_it_is_audited(
    publisher: TestClient, visitor: TestClient, project: Project, db_session: Session
) -> None:
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]
    assert visitor.get(f"/api/public-apps/{token}").json()["badge"] is not None

    hidden = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/badge", json={"shown": False}
    )

    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["publication"]["badge_shown"] is False
    assert visitor.get(f"/api/public-apps/{token}").json()["badge"] is None
    with tenant_scope(project.tenant_id):
        audit = db_session.exec(
            select(AuditLog).where(AuditLog.event_type == "public_app.badge.update")
        ).all()
    assert [entry.details["shown"] for entry in audit] == [False]

    shown = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/badge", json={"shown": True}
    )
    assert shown.json()["publication"]["badge_shown"] is True
    assert visitor.get(f"/api/public-apps/{token}").json()["badge"] is not None


def test_managers_name_the_campaign_the_badge_link_carries(
    publisher: TestClient, visitor: TestClient, project: Project, db_session: Session
) -> None:
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]
    url = f"/api/app-workspaces/{workspace['id']}/publication/badge"
    default = visitor.get(f"/api/public-apps/{token}").json()["badge"]

    tagged = publisher.put(
        url, json={"shown": True, "utm_source": "free-tool", "utm_campaign": "match-two-lists"}
    )
    toggled = publisher.put(url, json={"shown": True})
    served = visitor.get(f"/api/public-apps/{token}").json()["badge"]
    cleared = publisher.put(url, json={"shown": True, "utm_campaign": None})
    after_clear = visitor.get(f"/api/public-apps/{token}").json()["badge"]

    assert (default["utm_source"], default["utm_campaign"]) == (None, None)
    assert tagged.status_code == 200, tagged.text
    assert tagged.json()["publication"]["badge_utm_source"] == "free-tool"
    assert tagged.json()["publication"]["badge_utm_campaign"] == "match-two-lists"
    # Showing or hiding alone keeps the tags.
    assert toggled.json()["publication"]["badge_utm_campaign"] == "match-two-lists"
    assert (served["utm_source"], served["utm_campaign"]) == ("free-tool", "match-two-lists")
    assert served["referral_code"] == default["referral_code"]
    # A null restores that tag's default and leaves the other one.
    assert cleared.json()["publication"]["badge_utm_campaign"] is None
    assert (after_clear["utm_source"], after_clear["utm_campaign"]) == ("free-tool", None)
    with tenant_scope(project.tenant_id):
        audit = db_session.exec(
            select(AuditLog)
            .where(AuditLog.event_type == "public_app.badge.update")
            .order_by(AuditLog.created_at)
        ).all()
    assert [entry.details["changed"] for entry in audit] == [
        ["utm_campaign", "utm_source"],
        [],
        ["utm_campaign"],
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"shown": True, "utm_campaign": "Has Spaces"},
        {"shown": True, "utm_source": "x" * 65},
        {"shown": True, "utm_source": "-leading-dash"},
        {"shown": True, "utm_medium": "app_badge"},
    ],
)
def test_badge_campaign_tags_must_be_short_lowercase_slugs(
    publisher: TestClient, project: Project, body: dict[str, object]
) -> None:
    workspace = _app_workspace(publisher, project)
    _publish(publisher, workspace)

    refused = publisher.put(f"/api/app-workspaces/{workspace['id']}/publication/badge", json=body)

    assert refused.status_code == 422


def test_only_the_apps_managers_change_the_badge(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    _publish(publisher, workspace)

    refused = visitor.put(
        f"/api/app-workspaces/{workspace['id']}/publication/badge", json={"shown": False}
    )
    unknown = publisher.put(
        f"/api/app-workspaces/{uuid.uuid4()}/publication/badge", json={"shown": False}
    )

    assert refused.status_code == 401
    assert unknown.status_code == 404


def test_a_guest_apps_sign_in_answer_carries_the_badge(
    publisher: TestClient, visitor: TestClient, project: Project, db_session: Session
) -> None:
    workspace, link = _guest_link_app(publisher, project, db_session)

    detail = visitor.get(f"/api/public-apps/{link}").json()["detail"]
    publisher.put(f"/api/app-workspaces/{workspace['id']}/publication/badge", json={"shown": False})
    sign_in_page._sign_in_pages.clear()
    hidden = visitor.get(f"/api/public-apps/{link}").json()["detail"]

    assert detail["code"] == "sign_in_required"
    assert _CODE.fullmatch(detail["badge"]["referral_code"])
    assert detail["badge"]["app_id"] == workspace["id"]
    assert hidden["badge"] is None


def test_badge_views_and_clicks_are_personless_tenant_events(
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    recorded_analytics: RecordedAnalytics,
) -> None:
    _badge_events_unlimited(monkeypatch, [])
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]

    viewed = visitor.post(
        f"/api/public-apps/{token}/badge-events", json={"action": "viewed", "surface": "sign_in"}
    )
    clicked = visitor.post(
        f"/api/public-apps/{token}/badge-events", json={"action": "clicked", "surface": "chrome"}
    )

    assert (viewed.status_code, clicked.status_code) == (204, 204)
    (view,) = recorded_analytics.named("app_badge_viewed")
    (click,) = recorded_analytics.named("app_badge_clicked")
    assert view["properties"]["app_workspace_id"] == workspace["id"]
    assert view["properties"]["surface"] == "sign_in"
    assert click["properties"]["surface"] == "chrome"
    assert view["properties"]["$process_person_profile"] is False
    assert view["distinct_id"] == f"tenant_{project.tenant_id}"


def test_badge_events_refuse_unknown_fields_and_unusable_links(
    publisher: TestClient, visitor: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _badge_events_unlimited(monkeypatch, [])
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]

    extra = visitor.post(
        f"/api/public-apps/{token}/badge-events",
        json={"action": "viewed", "surface": "chrome", "email": "alex@northstar.example"},
    )
    unknown = visitor.post(
        "/api/public-apps/exapp_unknown/badge-events",
        json={"action": "viewed", "surface": "chrome"},
    )

    assert extra.status_code == 422
    assert unknown.status_code == 404


def test_badge_events_over_the_hourly_budget_are_dropped_not_refused(
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    recorded_analytics: RecordedAnalytics,
) -> None:
    from backend.api.public_apps import badge

    counts: list[int] = list(range(badge.BADGE_EVENTS_PER_HOUR))
    _badge_events_unlimited(monkeypatch, counts)
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]

    response = visitor.post(
        f"/api/public-apps/{token}/badge-events", json={"action": "viewed", "surface": "chrome"}
    )

    assert response.status_code == 204
    assert recorded_analytics.named("app_badge_viewed") == []
