"""Blocking map metadata must leave the shared request loop responsive."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.api.admin_entity import types
from backend.api.network import graph_admin as colors
from backend.api.network import graph_binary_route as binary
from backend.api.public_apps.scope import PublicAppRequest, admitted_public_app
from backend.api.public_apps.wrapping import original_route, public_variant
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.modules.public_apps.service import PublicAppScope


def _app(user: AuthUser, tenant_id: uuid.UUID) -> FastAPI:
    app = FastAPI()
    app.dependency_overrides[types.get_current_user] = lambda: user

    @app.middleware("http")
    async def tenant_context(request, call_next):
        with tenant_scope(tenant_id):
            return await call_next(request)

    @app.get("/responsive")
    async def responsive():
        return {"responsive": True}

    return app


def _read_while_responsive(app, path, project_id, entered, release):
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as requests:
        reading = requests.submit(client.get, path, params={"project_id": str(project_id)})
        try:
            assert entered.wait(5), "The real route never reached its blocking read"
            probe = requests.submit(client.get, "/responsive").result(timeout=1)
            assert probe.status_code == 200
            assert probe.json() == {"responsive": True}
            assert not reading.done(), "The metadata read should still be held"
        finally:
            release.set()
        return reading.result(timeout=5)


@pytest.mark.parametrize("public", [False, True], ids=["private", "public"])
def test_type_listing_does_not_block_other_requests(monkeypatch, public):
    project_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    user = AuthUser(user_id=str(uuid.uuid4()), email="u@example.test", display_name="User")
    session = Mock()

    @contextmanager
    def get_session():
        yield session

    monkeypatch.setattr(types, "get_session", get_session)
    capability = Mock()
    monkeypatch.setattr(types, "verify_project_capability", capability)
    monkeypatch.setattr(
        types,
        "verify_project_access",
        Mock(return_value=SimpleNamespace(id=project_id, tenant_id=tenant_id)),
    )
    monkeypatch.setattr(types, "list_operation_types", Mock(return_value=[]))
    entered, release = Event(), Event()
    inherited = []

    def definitions(*args, **kwargs):
        inherited.append(get_tenant_id())
        entered.set()
        assert release.wait(5), "The test must release its stalled definition read"
        return []

    monkeypatch.setattr(types, "list_type_definitions", definitions)
    app = _app(user, tenant_id)
    if public:
        publication = PublicAppRequest(
            scope=PublicAppScope(
                project_id=project_id,
                tenant_id=tenant_id,
                publication_id=uuid.uuid4(),
                display_name="App",
                sign_in=None,
            ),
            token="test-link",
        )
        app.dependency_overrides[admitted_public_app] = lambda: publication
        app.add_api_route(
            "/public/{token}/types",
            public_variant(original_route(types.router, types.list_, "GET")),
            methods=["GET"],
        )
        path = "/public/test-link/types"
    else:
        app.include_router(types.router)
        path = "/admin/entity-types"
    response = _read_while_responsive(app, path, project_id, entered, release)
    assert response.status_code == 200, response.text
    assert response.json() == []
    assert inherited == [tenant_id]
    assert capability.call_args.args[1] == project_id
    assert capability.call_args.args[3] == "ontology.schema.read"


def test_binary_graph_authorization_does_not_block_other_requests(monkeypatch):
    project_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    user = AuthUser(user_id=str(uuid.uuid4()), email="u@example.test", display_name="User")
    capabilities = frozenset({"ontology.data.read"})
    session = Mock()
    session.get.return_value = SimpleNamespace(tenant_id=tenant_id)

    @contextmanager
    def get_session():
        yield session

    monkeypatch.setattr(binary, "get_session", get_session)
    monkeypatch.setattr(binary, "verify_project_export_controls", Mock())
    entered, release = Event(), Event()
    inherited = []

    def authorize(*args, **kwargs):
        inherited.append(get_tenant_id())
        entered.set()
        assert release.wait(5), "The test must release its stalled authorization read"
        return SimpleNamespace(capabilities=capabilities)

    monkeypatch.setattr(binary, "verify_project_capability", authorize)
    build = Mock(return_value=(b"graph", {}, 200))
    monkeypatch.setattr(binary, "_build_tenant_scoped_binary_graph_response", build)
    monkeypatch.setattr(binary, "get_object_storage", Mock())
    app = _app(user, tenant_id)
    app.include_router(binary.router)
    response = _read_while_responsive(app, "/graph/binary", project_id, entered, release)
    assert response.status_code == 200, response.text
    assert response.content == b"graph"
    assert inherited == [tenant_id]
    assert build.call_args.args[:3] == (tenant_id, project_id, capabilities)


@pytest.mark.parametrize("kind", ["private-types", "public-types", "binary"])
def test_threaded_reads_preserve_project_refusals(monkeypatch, kind):
    project_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    user = AuthUser(user_id=str(uuid.uuid4()), email="u@example.test", display_name="User")

    @contextmanager
    def get_session():
        yield Mock()

    module = binary if kind == "binary" else types
    monkeypatch.setattr(module, "get_session", get_session)
    denied = Mock(side_effect=HTTPException(status_code=403, detail="denied"))
    monkeypatch.setattr(module, "verify_project_capability", denied)
    app = _app(user, tenant_id)
    if kind == "public-types":
        publication = PublicAppRequest(
            scope=PublicAppScope(
                project_id=project_id,
                tenant_id=tenant_id,
                publication_id=uuid.uuid4(),
                display_name="App",
                sign_in=None,
            ),
            token="test-link",
        )
        app.dependency_overrides[admitted_public_app] = lambda: publication
        app.add_api_route(
            "/public/{token}/types",
            public_variant(original_route(types.router, types.list_, "GET")),
            methods=["GET"],
        )
        path = "/public/test-link/types"
    else:
        app.include_router(module.router)
        path = "/graph/binary" if kind == "binary" else "/admin/entity-types"
    with TestClient(app) as client:
        response = client.get(path, params={"project_id": str(project_id)})
    assert response.status_code == (404 if kind == "public-types" else 403)
    if kind == "public-types":
        assert response.json() == {"detail": "Not found"}
        assert response.headers["cache-control"] == "no-store"
    denied.assert_called_once()


@pytest.mark.parametrize("public", [False, True], ids=["private", "public"])
def test_color_authorization_does_not_block_other_requests(monkeypatch, public):
    project_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    user = AuthUser(user_id=str(uuid.uuid4()), email="u@example.test", display_name="User")

    @contextmanager
    def get_session():
        yield Mock()

    monkeypatch.setattr(colors, "get_session", get_session)
    entered, release = Event(), Event()
    inherited = []

    def authorize(_session, requested_project, _user, capability):
        inherited.append((get_tenant_id(), requested_project, capability))
        entered.set()
        assert release.wait(5), "The test must release its stalled authorization read"
        raise HTTPException(status_code=403, detail="denied")

    monkeypatch.setattr(colors, "verify_project_capability", authorize)
    app = _app(user, tenant_id)
    if public:
        publication = PublicAppRequest(
            scope=PublicAppScope(
                project_id=project_id,
                tenant_id=tenant_id,
                publication_id=uuid.uuid4(),
                display_name="App",
                sign_in=None,
            ),
            token="test-link",
        )
        app.dependency_overrides[admitted_public_app] = lambda: publication
        app.add_api_route(
            "/public/{token}/colors",
            public_variant(original_route(colors.router, colors.get_graph_color_properties, "GET")),
            methods=["GET"],
        )
        path = "/public/test-link/colors"
    else:
        app.include_router(colors.router)
        path = "/color-properties"
    # A public read names its own project. Any other project is refused before
    # the handler runs (test_public_app_readable_project), so it never blocks.
    response = _read_while_responsive(app, path, project_id, entered, release)
    assert response.status_code == (404 if public else 403)
    if public:
        assert response.json() == {"detail": "Not found"}
        assert response.headers["cache-control"] == "no-store"
    assert inherited == [(tenant_id, project_id, "ontology.data.read")]
