"""Opening provider sign-in as a page works with an expired access cookie.

Reconnect links and ``window.location`` send the browser straight to the
authorize route, past the web app's token refresh. The route renews the
session from the refresh cookie, or sends a signed-out person to sign in and
back, and never answers a page load with a bare JSON 401.
"""

from urllib.parse import parse_qs, urlparse

import pytest

import backend.core.auth.tokens as tokens

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def google_provider(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "google_drive_client_id", "test-google-client")
    monkeypatch.setattr(settings, "google_drive_client_secret", "test-google-secret")


def _authorize(client, project):
    return client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={"project_id": str(project.id), "next": "/projects"},
        follow_redirects=False,
    )


def _goes_to_google(response):
    assert response.status_code == 307, response.text
    assert urlparse(response.headers["location"]).netloc == "accounts.google.com"


def test_valid_session_goes_straight_to_the_provider(client, project, admin_user):
    client.cookies.set("access_token", tokens.issue_token_pair(admin_user).access_token)

    response = _authorize(client, project)

    _goes_to_google(response)
    assert "access_token" not in response.cookies


def test_expired_access_cookie_is_renewed_from_the_refresh_cookie(client, project, admin_user):
    pair = tokens.issue_token_pair(admin_user)
    client.cookies.set("access_token", "expired-or-garbled")
    client.cookies.set("refresh_token", pair.refresh_token)

    response = _authorize(client, project)

    _goes_to_google(response)
    renewed = response.cookies.get("access_token")
    assert renewed and renewed != "expired-or-garbled"
    assert response.cookies.get("refresh_token") not in (None, pair.refresh_token)


def test_no_session_is_sent_to_sign_in_and_back(client, project):
    response = _authorize(client, project)

    assert response.status_code == 302, response.text
    target = urlparse(response.headers["location"])
    assert target.path == "/login"
    back = parse_qs(target.query)["next"][0]
    assert back.startswith("/api/connectors/oauth/google_drive/authorize?")
    assert parse_qs(urlparse(back).query)["project_id"] == [str(project.id)]


def test_refused_refresh_cookie_is_cleared_and_sent_to_sign_in(client, project):
    client.cookies.set("access_token", "expired-or-garbled")
    client.cookies.set("refresh_token", "not-a-refresh-token")

    response = _authorize(client, project)

    assert response.status_code == 302, response.text
    assert urlparse(response.headers["location"]).path == "/login"
    cleared = [value for name, value in response.headers.multi_items() if name == "set-cookie"]
    assert any(value.startswith("refresh_token=") and "Max-Age=0" in value for value in cleared)
