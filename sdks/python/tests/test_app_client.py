"""Reading through a registered app as its signed-in user."""

from __future__ import annotations

import httpx
import pytest
from lodge_sdk import ApiError, LodgeAppClient

APP_ID = "lapp_" + "0" * 32


def test_reads_go_to_the_apps_public_routes_with_the_users_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": [], "total": 0})

    with LodgeAppClient(
        base_url="https://lodge.test",
        app_id=APP_ID,
        token_provider=lambda force_refresh: "user.jwt.token",
        transport=httpx.MockTransport(handler),
    ) as lodge:
        lodge.ontology().list_entities(entity_type="athlete", limit=5)

    assert seen[0].url.path == f"/api/public-apps/{APP_ID}/ontology/entities/page"
    assert "project_id" not in seen[0].url.params
    assert seen[0].headers["authorization"] == "Bearer user.jwt.token"


def test_a_refused_token_is_refreshed_once() -> None:
    asked: list[bool] = []
    tokens: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        tokens.append(request.headers.get("authorization"))
        if len(tokens) == 1:
            return httpx.Response(401, json={"detail": {"code": "sign_in_required"}})
        return httpx.Response(200, json={"signed_in": True, "subject": "u1", "claims": {}})

    def provide(force_refresh: bool) -> str:
        asked.append(force_refresh)
        return "fresh.jwt.token" if force_refresh else "stale.jwt.token"

    with LodgeAppClient(
        base_url="https://lodge.test",
        app_id=APP_ID,
        token_provider=provide,
        transport=httpx.MockTransport(handler),
    ) as lodge:
        assert lodge.get_viewer() == {"signed_in": True, "subject": "u1", "claims": {}}

    assert asked == [False, True]
    assert tokens == ["Bearer stale.jwt.token", "Bearer fresh.jwt.token"]


def test_a_second_refusal_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={})

    with LodgeAppClient(
        base_url="https://lodge.test",
        app_id=APP_ID,
        token_provider=lambda force_refresh: "any.jwt.token",
        transport=httpx.MockTransport(handler),
    ) as lodge:
        with pytest.raises(ApiError) as raised:
            lodge.get_viewer()
    assert raised.value.status == 401


def test_only_app_ids_and_ontology_reads_are_accepted() -> None:
    with pytest.raises(ValueError):
        LodgeAppClient(base_url="https://lodge.test", app_id="exk_secret")
    with LodgeAppClient(
        base_url="https://lodge.test",
        app_id=APP_ID,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    ) as lodge:
        with pytest.raises(ValueError):
            lodge._http.get("/api/admin/users")


def test_entity_search_goes_to_the_apps_public_network_route() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [], "total": 0})

    with LodgeAppClient(
        base_url="https://lodge.test",
        app_id=APP_ID,
        transport=httpx.MockTransport(handler),
    ) as lodge:
        lodge.ontology().search_entities("Boyd")

    assert seen[0].url.path == f"/api/public-apps/{APP_ID}/network/search"
    assert "project_id" not in seen[0].url.params
