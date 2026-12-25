"""HTTP application, user and authentication fixtures shared across test suites."""

from __future__ import annotations

import functools
import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.models.access.users import User
from backend.tests.support.database_fixtures import _route_control_sessions_to_test_factory


@functools.lru_cache(maxsize=1)
def _shared_api_app(production_app: FastAPI) -> FastAPI:
    """One app per test process: registering every route takes over a second.

    Building it per test made that the cost of most API tests, and each copy
    stayed in memory until the process ended.
    """
    from starlette.middleware.sessions import SessionMiddleware

    from backend.config import settings
    from backend.core.middleware.project_branch_context import ProjectBranchContextMiddleware
    from backend.core.middleware.public_errors import PublicErrorMiddleware
    from backend.core.middleware.server_timing import ServerTimingMiddleware
    from backend.core.middleware.tenant_context import TenantContextMiddleware
    from backend.core.observability.openapi import configure_openapi
    from backend.main import register_api_routers
    from backend.modules.permissions.data_access.operation_gate import FieldWriteRefused

    # Mirror main.py's FastAPI constructor so the OpenAPI spec
    # tests see the same info/version/license metadata as prod.
    # Skipping this would let the test pass while the real spec
    # regressed.
    fastapi_app = FastAPI(
        title=settings.app_name,
        description="test app",
        version=settings.api_version,
        contact={
            "name": "Lodge",
            "url": "https://github.com/lodge-data/lodge",
        },
        license_info={
            "name": "Apache-2.0",
            "url": "https://www.apache.org/licenses/LICENSE-2.0",
        },
        exception_handlers={
            FieldWriteRefused: production_app.exception_handlers[FieldWriteRefused]
        },
        debug=True,
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        swagger_ui_oauth2_redirect_url="/api/docs/oauth2-redirect",
    )
    # Mirror main.py: raw internal error text never leaves in a JSON answer.
    fastapi_app.add_middleware(PublicErrorMiddleware)
    fastapi_app.add_middleware(SessionMiddleware, secret_key=settings.secret_key)
    # Mirror main.py: TenantContextMiddleware reads ``X-Tenant-Id`` and
    # stamps the per-request contextvar. Without this in tests, header
    # path tests for the tenant-context contextvar wouldn't fire.
    fastapi_app.add_middleware(TenantContextMiddleware)
    fastapi_app.add_middleware(ProjectBranchContextMiddleware)
    fastapi_app.add_middleware(ServerTimingMiddleware)
    # Mirror main.py: database refusals (an unusable Library folder, a write
    # that needs key authority) answer as HTTP errors, not server errors.
    from backend.api.admin.tenant_ai_setup import register_ai_not_configured_refusal
    from backend.api.auth.tenant_capabilities import register_tenant_capability_refusal
    from backend.api.library.destination_errors import register_destination_refusal
    from backend.core.middleware.gateway_db_budget import register_database_budget_refusal

    register_destination_refusal(fastapi_app)
    register_database_budget_refusal(fastapi_app)
    register_tenant_capability_refusal(fastapi_app)
    register_ai_not_configured_refusal(fastapi_app)
    register_api_routers(fastapi_app)
    configure_openapi(fastapi_app)
    return fastapi_app


@pytest.fixture
def app(
    session_factory, redis_client, async_redis, engine: Engine, monkeypatch
) -> Iterator[FastAPI]:
    """The API with its session factory pointed at the test database.

    We don't run main.py's lifespan because it starts the zombie reaper,
    seeds models, runs migrations, etc. Instead we construct the app
    skeleton by hand and delegate router registration to
    `backend.main.register_api_routers` so the list can't drift.
    """
    from backend.api.auth import set_auth_provider
    from backend.api.deps import set_session_factory
    from backend.core.auth.local import LocalAuthProvider
    from backend.main import app as production_app

    # The first import of ``backend.main`` imports ``backend.workers``, which
    # registers the worker control pool (the app database, not the test
    # session) over the autouse routing; route it back.
    _route_control_sessions_to_test_factory(monkeypatch)
    set_session_factory(session_factory)
    set_auth_provider(LocalAuthProvider(session_factory=session_factory))

    fastapi_app = _shared_api_app(production_app)
    # Router imports can register production pools; restore the test session
    # for request and control reads after registration.
    from backend.core.db import session as db_session_module

    set_session_factory(session_factory)
    db_session_module.set_control_session_factory(db_session_module.get_session)
    monkeypatch.setattr(
        "backend.modules.metering.operation.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.get_control_session", lambda: Session(engine)
    )

    # The app is shared, so whatever one test changes on it is undone after.
    routes = list(fastapi_app.router.routes)
    middleware = list(fastapi_app.user_middleware)
    handlers = dict(fastapi_app.exception_handlers)
    state = dict(fastapi_app.state._state)
    yield fastapi_app
    fastapi_app.dependency_overrides.clear()
    fastapi_app.router.routes[:] = routes
    fastapi_app.user_middleware[:] = middleware
    fastapi_app.exception_handlers.clear()
    fastapi_app.exception_handlers.update(handlers)
    fastapi_app.state._state.clear()
    fastapi_app.state._state.update(state)
    fastapi_app.middleware_stack = None
    fastapi_app.openapi_schema = None


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    from backend.tests.support.response_contracts import install_response_contract_check

    with TestClient(app) as test_client:
        install_response_contract_check(test_client)
        yield test_client


# ---------------------------------------------------------------------------
# User + auth fixtures
# ---------------------------------------------------------------------------


def _create_user(
    session: Session,
    *,
    email: str,
    is_admin: bool = False,
    password: str = "test-password-1234",
) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password(password),
        is_admin=is_admin,
        is_active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@pytest.fixture
def admin_user(db_session: Session) -> User:
    return _create_user(db_session, email="admin@test.local", is_admin=True)


@pytest.fixture
def normal_user(db_session: Session) -> User:
    return _create_user(db_session, email="user@test.local", is_admin=False)


def _token_for(user: User) -> str:
    """Mint a valid access token for a user without going through /auth/login."""
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    return pair.access_token


@pytest.fixture
def admin_client(client: TestClient, admin_user: User) -> TestClient:
    token = _token_for(admin_user)
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client


@pytest.fixture
def user_client(client: TestClient, normal_user: User) -> TestClient:
    token = _token_for(normal_user)
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client


# ---------------------------------------------------------------------------
# Common domain fixtures
# ---------------------------------------------------------------------------
