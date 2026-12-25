from __future__ import annotations

from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient

from backend.core.middleware.api_cache import ApiCacheMiddleware


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(ApiCacheMiddleware)

    @app.get("/api/plain")
    def plain() -> dict:
        return {"ok": True}

    @app.get("/api/ended")
    def ended() -> dict:
        raise HTTPException(
            status_code=410,
            detail={"code": "view_as_unavailable", "message": "This view-as session has ended."},
        )

    @app.get("/api/kept")
    def kept(response: Response) -> dict:
        response.headers["Cache-Control"] = "private, max-age=3600"
        response.headers["Vary"] = "Accept-Encoding"
        return {"ok": True}

    @app.get("/api/tagged")
    def tagged(response: Response) -> dict:
        response.headers["ETag"] = '"abc"'
        return {"ok": True}

    @app.get("/api/any")
    def any_viewer(response: Response) -> dict:
        response.headers["Vary"] = "*"
        return {"ok": True}

    @app.get("/healthz/live")
    def live() -> dict:
        return {"ok": True}

    return TestClient(app)


def test_a_refusal_is_never_kept_and_varies_on_view_as() -> None:
    response = _client().get("/api/ended")
    assert response.status_code == 410
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["vary"] == "X-Lodge-View-As"


def test_a_plain_answer_is_never_kept() -> None:
    response = _client().get("/api/plain")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["vary"] == "X-Lodge-View-As"


def test_an_answer_kept_on_purpose_stays_kept_per_viewer() -> None:
    response = _client().get("/api/kept")
    assert response.headers["cache-control"] == "private, max-age=3600"
    assert response.headers["vary"] == "Accept-Encoding, X-Lodge-View-As"


def test_a_tagged_answer_is_revalidated_instead_of_dropped() -> None:
    response = _client().get("/api/tagged")
    assert response.headers["cache-control"] == "private, no-cache"


def test_vary_any_already_covers_the_view_as_header() -> None:
    assert _client().get("/api/any").headers["vary"] == "*"


def test_routes_outside_the_api_are_left_alone() -> None:
    response = _client().get("/healthz/live")
    assert "cache-control" not in response.headers
    assert "vary" not in response.headers


def test_the_production_app_installs_it() -> None:
    from backend.main import app

    assert ApiCacheMiddleware in [middleware.cls for middleware in app.user_middleware]
