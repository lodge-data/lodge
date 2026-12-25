"""Public self-serve signup route boundaries: intake, providers, the verify page."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION, SelfServeSignupError

TOKEN = "mailbox-capability-token"
IDEA = "Monitor supplier delays and produce a daily exception briefing."


def _payload() -> dict[str, object]:
    return {
        "email": "alex@northstar.example",
        "intended_workflow": IDEA,
        "terms_version": CURRENT_TERMS_VERSION,
    }


@pytest.fixture
def intake(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Record what the route hands to ``create_or_refresh_signup`` and skip the email."""
    calls: list[dict] = []

    def _create(*_args, **kwargs):
        calls.append(kwargs)
        return (
            SimpleNamespace(email=kwargs["email"], expires_at=datetime.now(timezone.utc)),
            "verification-token",
        )

    monkeypatch.setattr("backend.api.self_serve.create_or_refresh_signup", _create)
    monkeypatch.setattr(
        "backend.api.self_serve.send_self_serve_verification_email", lambda *_a, **_k: None
    )
    return calls


def test_honeypot_returns_generic_response_without_intake(client, monkeypatch) -> None:
    def unexpected(*args, **kwargs):
        raise AssertionError("honeypot reached signup")

    monkeypatch.setattr("backend.api.self_serve.create_or_refresh_signup", unexpected)
    response = client.post("/api/self-serve/signup", json={**_payload(), "website": "spam"})
    assert response.status_code == 202
    assert response.json() == {"message": "Check your email for a verification link."}


def test_signup_needs_only_an_email_and_sends_verification(client: TestClient, monkeypatch) -> None:
    sent: list[dict] = []
    intake: list[dict] = []

    def _create(*_args, **kwargs):
        intake.append(kwargs)
        return (
            SimpleNamespace(email=kwargs["email"], expires_at=datetime.now(timezone.utc)),
            "verification-token",
        )

    monkeypatch.setattr("backend.api.self_serve.create_or_refresh_signup", _create)
    monkeypatch.setattr(
        "backend.api.self_serve.send_self_serve_verification_email",
        lambda *_args, **kwargs: sent.append(kwargs),
    )

    response = client.post(
        "/api/self-serve/signup",
        json={"email": "alex@northstar.example", "terms_version": CURRENT_TERMS_VERSION},
    )

    assert response.status_code == 202
    assert response.json() == {"message": "Check your email for a verification link."}
    assert sent[0]["token"] == "verification-token"
    assert intake[0]["display_name"] is None
    assert intake[0]["intended_workflow"] is None
    assert intake[0]["starting_use_case"] is None


def test_signup_passes_the_idea_name_and_use_case(client: TestClient, intake) -> None:
    response = client.post(
        "/api/self-serve/signup",
        json={
            **_payload(),
            "display_name": "Alex Morgan",
            "starting_use_case": "inbound-receiving",
            "referral_source": "Search",
        },
    )

    assert response.status_code == 202
    [call] = intake
    assert call["display_name"] == "Alex Morgan"
    assert call["intended_workflow"] == IDEA
    assert call["starting_use_case"] == "inbound-receiving"
    assert call["referral_source"] == "Search"
    assert call["terms_version"] == CURRENT_TERMS_VERSION


def test_old_trial_form_fields_are_ignored(client: TestClient, intake) -> None:
    response = client.post(
        "/api/self-serve/signup",
        json={
            **_payload(),
            "billing_interval": "yearly",
            "company": "Northstar",
            "terms_accepted": True,
        },
    )

    assert response.status_code == 202
    assert not {"billing_interval", "company"} & set(intake[0])
    assert (intake[0]["plan"], intake[0]["interval"]) == (None, None)


def test_signup_passes_the_pricing_page_plan_through(client: TestClient, intake) -> None:
    response = client.post(
        "/api/self-serve/signup",
        json={**_payload(), "plan": "starter", "interval": "year"},
    )

    assert response.status_code == 202
    assert (intake[0]["plan"], intake[0]["interval"]) == ("starter", "year")


def test_a_malformed_plan_is_never_refused(client: TestClient, intake) -> None:
    response = client.post(
        "/api/self-serve/signup",
        json={**_payload(), "plan": {"name": "growth"}, "interval": "x" * 200},
    )

    assert response.status_code == 202
    assert (intake[0]["plan"], intake[0]["interval"]) == (None, None)


def test_signup_passes_attribution_through_and_never_refuses_a_malformed_one(
    client: TestClient, intake
) -> None:
    attributed = {
        "ref": "lr_0123456789abcdef",
        "utm_source": "built_with_lodge",
        "utm_medium": "app_badge",
        "utm_campaign": "4f6c1d2e-0000-4000-8000-000000000001",
        "first_touch_at": "2026-11-28T10:00:00Z",
    }

    responses = [
        client.post(
            "/api/self-serve/signup",
            json={**_payload(), "email": f"alex{index}@northstar.example", "attribution": value},
        )
        for index, value in enumerate((attributed, "not-an-object", {"ref": "x" * 5000}, None))
    ]

    assert [response.status_code for response in responses] == [202, 202, 202, 202]
    first = intake[0]["attribution"]
    assert (first.ref, first.utm_source, first.utm_medium) == (
        "lr_0123456789abcdef",
        "built_with_lodge",
        "app_badge",
    )
    assert first.first_touch_at == datetime(2026, 11, 28, 10, tzinfo=timezone.utc)
    assert intake[1]["attribution"] is None
    assert (intake[2]["attribution"].ref, intake[2]["attribution"].ref_received) == (None, True)
    assert intake[3]["attribution"] is None


@pytest.mark.parametrize(
    "change",
    [{"email": None}, {"terms_version": None}, {"intended_workflow": "x" * 8001}],
)
def test_signup_refuses_malformed_requests(client: TestClient, intake, change: dict) -> None:
    body = {key: value for key, value in {**_payload(), **change}.items() if value is not None}
    response = client.post("/api/self-serve/signup", json=body)
    assert response.status_code == 422
    assert intake == []


def test_signup_validation_error_is_safe_and_actionable(client: TestClient, monkeypatch) -> None:
    def _reject(*_args, **_kwargs):
        raise SelfServeSignupError("Accept the current terms to continue.")

    monkeypatch.setattr("backend.api.self_serve.create_or_refresh_signup", _reject)

    response = client.post("/api/self-serve/signup", json=_payload())

    assert response.status_code == 422
    assert response.json() == {"detail": "Accept the current terms to continue."}


@pytest.mark.parametrize(
    ("self_serve", "google", "microsoft", "expected"),
    [
        (True, True, True, {"google": True, "microsoft": True}),
        (True, True, False, {"google": True, "microsoft": False}),
        (True, False, True, {"google": False, "microsoft": True}),
        (False, True, True, {"google": False, "microsoft": False}),
    ],
)
def test_providers_lists_the_sign_ins_that_can_create_an_organization(
    client: TestClient, monkeypatch, self_serve, google, microsoft, expected
) -> None:
    monkeypatch.setattr(settings, "self_serve_enabled", self_serve)
    monkeypatch.setattr(settings, "google_signin_client_id", "g-client" if google else "")
    monkeypatch.setattr(settings, "google_signin_client_secret", "g-secret")
    monkeypatch.setattr(settings, "microsoft_signin_client_id", "m-client" if microsoft else "")
    monkeypatch.setattr(settings, "microsoft_signin_client_secret", "m-secret")

    response = client.get("/api/self-serve/providers")

    assert response.status_code == 200
    assert response.json() == expected


def test_verify_page_with_an_unknown_link_says_it_does_not_work(client: TestClient) -> None:
    response = client.get(f"/api/self-serve/verify?token={TOKEN}")

    assert response.status_code == 400
    assert "This link does not work." in response.text
    assert "Choose a password" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_verify_post_with_an_unknown_link_creates_nothing(client: TestClient, monkeypatch) -> None:
    def unexpected(*_args, **_kwargs):
        raise AssertionError("an unknown link reached provisioning")

    monkeypatch.setattr("backend.api.self_serve.complete_email_signup", unexpected)

    response = client.post(
        f"/api/self-serve/verify?token={TOKEN}",
        data={"password": "correct horse battery"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert "This link does not work." in response.text
    assert "access_token=" not in response.headers.get("set-cookie", "")


def _counted(count: int) -> Callable[..., SimpleNamespace]:
    return lambda *_args, **_kwargs: SimpleNamespace(counts=[count])


def test_verify_post_is_rate_limited(client: TestClient, monkeypatch) -> None:
    past_limit = settings.self_serve_signup_requests_per_hour_ip * 4 + 1
    monkeypatch.setattr("backend.api.self_serve.count_in_window", _counted(past_limit))

    response = client.post(
        f"/api/self-serve/verify?token={TOKEN}", data={"password": "correct horse battery"}
    )

    assert response.status_code == 429


def test_the_template_list_outlasts_the_signup_limit_so_a_chosen_template_still_shows(
    client: TestClient,
    monkeypatch,
) -> None:
    offered = [{"key": "cycle-count-variance", "name": "Cycle count variance", "description": "d"}]
    monkeypatch.setattr("backend.api.self_serve.list_use_cases", lambda _session: offered)
    past_signup_limit = settings.self_serve_signup_requests_per_hour_ip + 1
    monkeypatch.setattr("backend.api.self_serve.count_in_window", _counted(past_signup_limit))

    response = client.get("/api/self-serve/use-cases")

    assert response.status_code == 200
    assert response.json() == offered


def test_the_template_list_is_still_limited_per_visitor(client: TestClient, monkeypatch) -> None:
    past_list_limit = settings.self_serve_use_case_list_requests_per_hour_ip + 1
    monkeypatch.setattr("backend.api.self_serve.count_in_window", _counted(past_list_limit))

    response = client.get("/api/self-serve/use-cases")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "3600"
