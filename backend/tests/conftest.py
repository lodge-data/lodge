"""Shared fixtures for the backend test suite.

Design notes:

- **Postgres**: a dedicated local or testcontainer database is migrated at
  session scope. Every test function gets a savepoint-based transaction that
  rolls back at teardown without rebuilding the schema per test.

- **Redis**: `fakeredis` is patched into `backend.core.clients.redis.get_redis`
  at session scope. No real Redis required. Tests that care about Redis
  state use the `redis_client` fixture which wipes the fake between tests.

- **HTTP**: `respx` intercepts all httpx calls globally via a session
  fixture. Any test that makes an unmocked HTTP call fails loudly.

- **Auth**: the `client` fixture builds a FastAPI TestClient with the
  session factory + auth provider overridden. The `admin_client` and
  `user_client` fixtures layer a pre-seeded user on top and set a valid
  JWT cookie.
"""

from __future__ import annotations

import os

# Force-set test-critical env vars BEFORE importing any backend modules.
# We don't use setdefault here because the surrounding dev container may
# already export e.g. LODGE_SECRET_KEY=dev-only-not-for-production, which
# is shorter than the 32-byte minimum PyJWT wants. Tests should be hermetic.
os.environ["LODGE_SECRET_KEY"] = "test-secret-key-for-pytest-suite-only-do-not-use-in-production"
os.environ["LODGE_DEBUG"] = "true"
os.environ["LODGE_COOKIE_SECURE"] = "false"
os.environ["LODGE_AUTO_EXTRACT_ENTITIES"] = "false"
# Each worker would hold a second copy of the application; its own tests turn it on.
os.environ["LODGE_AGENT_READER_HOST"] = "false"
os.environ["LODGE_OBJECT_STORAGE_BACKEND"] = "local"
# A developer .env may carry a real PostHog key; tests never send analytics.
os.environ["LODGE_POSTHOG_API_KEY"] = ""

import sys
import uuid
from collections.abc import Iterator
from typing import Any

import fakeredis
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.support.acting_person import (
    acting_admin as acting_admin,
)
from backend.tests.support.acting_person import (
    acting_member as acting_member,
)
from backend.tests.support.analytics import (  # noqa: F401 - fixture exports
    recorded_analytics,
)
from backend.tests.support.connector_writer_fakes import (  # noqa: F401 - fixture exports
    write_context,
    write_events,
    writer_api,
)
from backend.tests.support.database_fixtures import (  # noqa: F401 - fixture exports
    DEFAULT_TEST_TENANT_ID,
    _route_control_sessions_to_test_factory,
)
from backend.tests.support.database_fixtures import (
    database_url as database_url,
)
from backend.tests.support.database_fixtures import (
    db_session as db_session,
)
from backend.tests.support.database_fixtures import (
    engine as engine,
)
from backend.tests.support.database_fixtures import (
    isolated_access_principal as isolated_access_principal,
)
from backend.tests.support.database_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.database_fixtures import (
    runtime_database_url as runtime_database_url,
)
from backend.tests.support.database_fixtures import (
    shared_schema_revision_is_kept as shared_schema_revision_is_kept,
)
from backend.tests.support.http_fixtures import (  # noqa: F401 - fixture exports
    _create_user as _create_user,
)
from backend.tests.support.http_fixtures import (
    _token_for as _token_for,
)
from backend.tests.support.http_fixtures import (
    admin_client as admin_client,
)
from backend.tests.support.http_fixtures import (
    admin_user as admin_user,
)
from backend.tests.support.http_fixtures import (
    app as app,
)
from backend.tests.support.http_fixtures import (
    client as client,
)
from backend.tests.support.http_fixtures import (
    normal_user as normal_user,
)
from backend.tests.support.http_fixtures import (
    user_client as user_client,
)
from backend.tests.support.model_registry import register_test_models

register_test_models()


@pytest.fixture
def native_scratch_for_small_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep small Arrow fixtures independent of host disk headroom."""
    from backend.modules.ontology.tabular_mapping.materialization import native_store

    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 64 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 64 * 1024 * 1024)


@pytest.fixture(autouse=True)
def _control_sessions_follow_the_test_session_factory(monkeypatch) -> None:
    """Route ``get_control_session`` through whatever factory a test installs.

    Tests bind one savepoint-isolated session with ``set_session_factory``;
    admission and metering must see the rows it writes. Production registers
    a separate control pool instead (``backend/app_lifespan.py``,
    ``backend/workers/__init__.py``).
    """
    _route_control_sessions_to_test_factory(monkeypatch)


@pytest.fixture(autouse=True)
def _fresh_request_admission(monkeypatch) -> Iterator[None]:
    """Request admission keeps per-process state; no test inherits another's.

    The in-flight ceiling store defaults to an unreachable address, so a
    developer's own Redis is never touched; tests of the Redis path point
    ``settings.redis_url`` at a server they start.
    """
    from backend.config import settings
    from backend.modules.metering.request_admission import admission

    monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:1/0")
    admission.reset()
    yield
    admission.reset()


@pytest.fixture(autouse=True)
def _patched_object_storage_ends_with_its_test() -> Iterator[None]:
    """A module first imported while a test fakes storage must not keep the fake.

    ``from factory import get_object_storage`` copies whatever the factory holds at
    import time, and undoing the patch does not reach that copy.
    """
    from backend.modules.object_storage import factory

    real = factory.get_object_storage
    loaded = set(sys.modules)
    yield
    for name in set(sys.modules) - loaded:
        module = sys.modules[name]
        if name.startswith("backend.") and hasattr(module, "get_object_storage"):
            module.get_object_storage = real


@pytest.fixture(autouse=True)
def _isolated_tenant_context() -> Iterator[None]:
    """Start every test with no ambient tenant and restore it afterwards.

    ``set_current_tenant_id`` is first-stamp-wins and never resets, so a tenant
    stamped by one test would otherwise leak into every later test in the
    process, where ``TenantMixin``'s before-insert hook silently assigns it to
    rows the test wrote with ``tenant_id=None``.
    """
    from backend.core.middleware.tenant_context import _current_tenant_id

    token = _current_tenant_id.set(None)
    try:
        yield
    finally:
        _current_tenant_id.reset(token)


@pytest.fixture(autouse=True)
def read_cache_redis(monkeypatch: pytest.MonkeyPatch) -> fakeredis.FakeRedis:
    """Give every test its own response-cache Redis, never a shared real one.

    The entity response cache stores bytes under identities derived from the
    request; a real Redis would carry entries from one test into the next. The
    circuit breaker and the per-process trigger check start fresh too.
    """
    from backend.modules.ontology.property_values.definitions import (
        clear_property_definition_cache,
    )
    from backend.modules.ontology.read_cache import fence, store

    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(store, "_read_client", fake)
    monkeypatch.setattr(store, "_write_client", fake)
    monkeypatch.setattr(store, "_breaker_open_until", 0.0)
    monkeypatch.setattr(fence, "_triggers_checked_at", -1e9)
    clear_property_definition_cache()
    monkeypatch.setattr(fence, "_relationship_triggers_checked_at", -1e9)
    return fake


@pytest.fixture(autouse=True)
def _fresh_custom_domain_host_cache() -> Iterator[None]:
    """Each test starts with no cached custom-domain answers (rows roll back)."""
    try:
        from backend.enterprise.tenants.request_host import forget_cached_hosts
    except ModuleNotFoundError as exc:
        if not (exc.name or "").startswith("backend.enterprise"):
            raise
        # A community checkout has no backend/enterprise/ and no custom domains.
        yield
        return

    forget_cached_hosts()
    yield
    forget_cached_hosts()


@pytest.fixture
def without_default_test_tenant(db_session: Session) -> None:
    """Retire the seeded default tenant for one test's transaction.

    For tests that describe a deployment's whole tenant set, such as
    single-tenant inference or tenant caps, where the seed is an extra active
    tenant. The soft delete rolls back with the test.
    """
    db_session.execute(
        text("UPDATE tenants SET status = 'deleted', deleted_at = now() WHERE id = :id"),
        {"id": DEFAULT_TEST_TENANT_ID},
    )


@pytest.fixture
def provisioned_tenant(db_session: Session):
    """An active tenant other than the default, created the way production does.

    Use it wherever a test needs a second tenant id (an ``X-Tenant-Id`` header,
    a tenant-scoped user): metering admission refuses a tenant with no row. The
    in-process ``app`` hands admission this same ``db_session``, so the row is
    visible to it and still rolls back with the test.
    """
    from backend.modules.tenants.service import create_tenant

    suffix = uuid.uuid4().hex[:8]
    tenant = create_tenant(db_session, name=f"Provisioned {suffix}", slug=f"provisioned-{suffix}")
    db_session.commit()
    return tenant


@pytest.fixture
def session_factory(db_session: Session, monkeypatch: pytest.MonkeyPatch):
    """Factory that returns the same test session for every call.

    The app code does `with session_factory() as session: ...` — the
    context manager's `__exit__` must NOT close our test session.
    Wrap it in a context-manager class that forwards access but
    no-ops on close.

    Request admission wakes every second on its own thread and would use this
    one session while a request or the test is using it, so it is not started.
    """
    from backend.modules.metering.request_admission import admission

    monkeypatch.setattr(admission, "_ensure_maintenance", lambda: None)

    class _ScopedSession:
        def __init__(self, inner: Session):
            self._inner = inner

        def __enter__(self):
            return self._inner

        def __exit__(self, *args):
            # Don't close — the db_session fixture owns lifecycle.
            return False

    def factory():
        return _ScopedSession(db_session)

    return factory


# ---------------------------------------------------------------------------
# Redis (fakeredis)
# ---------------------------------------------------------------------------


@pytest.fixture
def redis_client(monkeypatch) -> fakeredis.FakeRedis:
    """Patch get_redis() to return a fresh fakeredis instance."""
    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(
        "backend.core.clients.redis.get_redis",
        lambda: fake,
    )
    return fake


@pytest.fixture
def async_redis(monkeypatch):
    """Patch ``backend.core.auth.tokens.get_redis`` (the async client
    used by the JWT validation, revocation, and idle-timeout paths)
    with an in-memory fakeredis. Distinct from ``redis_client`` because
    that fixture covers the SYNC client at ``backend.core.clients.redis``;
    these two are intentionally separate clients in production code."""
    import fakeredis.aioredis

    import backend.core.auth.tokens as _tokens

    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def _fake_get_redis():
        return fake

    monkeypatch.setattr(_tokens, "get_redis", _fake_get_redis)
    return fake


# ---------------------------------------------------------------------------
# HTTP interception
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def mock_httpx() -> Iterator[respx.MockRouter]:
    """Intercept every httpx call across every test.

    Any test that makes an unmocked HTTP call triggers respx's
    `assert_all_mocked=True` and fails. Tests that need real mocks
    add them to this router via `mock_httpx.get(...)`.
    """
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


@pytest.fixture(autouse=True)
def _providers_do_not_name_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Asking a provider which account signed in is a network call.

    Every test runs as if the provider will not say, and a login keeps the
    account recorded on its row. Tests of the account guard stub an answer.
    """
    from backend.api.connectors import oauth_identity
    from backend.core.connectors.oauth import account_tokens
    from backend.core.connectors.oauth.identity import IdentityUnavailable

    def unavailable(*_args: object, **_kwargs: object) -> None:
        raise IdentityUnavailable("Tests do not ask providers who signed in.")

    monkeypatch.setattr(oauth_identity, "identity_from_sign_in", unavailable)
    monkeypatch.setattr(
        oauth_identity,
        "current_identity",
        lambda _session, account, _spec: oauth_identity.stored_identity(account),
    )
    monkeypatch.setattr(account_tokens, "identity_from_credentials", unavailable)
    monkeypatch.setattr(account_tokens, "learn_account_identity", lambda *_args: None)


@pytest.fixture(autouse=True)
def _reset_login_rate_limiter() -> Iterator[None]:
    """Clear the in-memory login-rate-limiter dict between tests.

    The limiter at ``backend.api.auth._login_attempts`` is process-
    global; tests that exercise login or MFA endpoints would otherwise
    pollute later tests with their attempt counts and trigger 429s.
    """
    import backend.api.auth as _auth_module

    _auth_module._login_attempts.clear()
    yield
    _auth_module._login_attempts.clear()


# ---------------------------------------------------------------------------
# App + test client
# ---------------------------------------------------------------------------


@pytest.fixture
def project(db_session: Session, admin_user: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        name="Test Project",
        description="pytest fixture",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


@pytest.fixture
def seed_tag_assets(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give tag API tests real assets for their tag-creation requests."""
    from backend.models.documents.documents import Document
    from backend.models.tables.data_tables import DataTable

    original_post = TestClient.post

    def post_with_asset(client: TestClient, url: str, **kwargs):
        body = kwargs.get("json")
        if isinstance(body, dict) and url.startswith("/api/projects/") and url.endswith("/tags"):
            kind = body.get("asset_kind")
            raw_id = body.get("asset_id")
            try:
                project_id = uuid.UUID(url.split("/")[3])
                asset_id = uuid.UUID(raw_id)
            except (ValueError, TypeError, IndexError, AttributeError):
                return original_post(client, url, **kwargs)
            owner = db_session.get(Project, project_id)
            if (
                owner is not None
                and kind == "document"
                and db_session.get(Document, asset_id) is None
            ):
                db_session.add(
                    Document(
                        id=asset_id,
                        project_id=project_id,
                        tenant_id=owner.tenant_id,
                        title="Tag test asset",
                        source_path=f"tag-test/{asset_id}",
                    )
                )
                db_session.commit()
            elif (
                owner is not None
                and kind == "datatable"
                and db_session.get(DataTable, asset_id) is None
            ):
                db_session.add(
                    DataTable(
                        id=asset_id,
                        project_id=project_id,
                        tenant_id=owner.tenant_id,
                        display_name="Tag test asset",
                        pg_table_name=f"tag_test_{asset_id.hex}",
                    )
                )
                db_session.commit()
        return original_post(client, url, **kwargs)

    monkeypatch.setattr(TestClient, "post", post_with_asset)


@pytest.fixture
def connector(db_session: Session, project: Project) -> ConnectorConfig:
    """A Google Drive connector with fake credentials in the same project."""
    from backend.core.connectors.security.crypto import encrypt_credentials

    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Test Drive",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake-test-token"}),
        status="active",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    return connector


@pytest.fixture
def coingecko_connector(db_session: Session, project: Project) -> ConnectorConfig:
    """A CoinGecko connector with a valid baseline config.

    CoinGecko is no-credentials but its Source.__init__ enforces
    semantic validation on ``coin_ids``, so it's the right fixture for
    exercising the PATCH semantic-validation + recovery paths.
    """
    from backend.core.connectors.security.crypto import encrypt_credentials

    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        display_name="Test CoinGecko",
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={"coin_ids": ["bitcoin"]},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    return connector


@pytest.fixture
def install_fake_adjudicator(monkeypatch: pytest.MonkeyPatch):
    """Install a deterministic categorical adjudicator for probabilistic runs.

    The resolution cutover removed the numeric scorer: a probabilistic contract
    now hard-fails at the run preflight unless the served M3 reranker or the
    configured chat LLM judge is available, and every scored pair yields one of
    the five categorical outcomes rather than a match score. This factory stands
    a fake judge in for that adjudicator (and satisfies the preflight) so the full
    dispatch runs offline.

    Call it with no arguments for the default decider -- identical-canonical-name
    pairs rule ``same_entity``, everything else ``distinct`` -- or pass a custom
    ``decider(left_entity, right_entity) -> PairResolution`` to reproduce a
    specific merge/distinct/specialization/review mix.
    """

    import backend.modules.ontology.identity_resolution.candidates.candidates as cc
    import backend.modules.ontology.identity_resolution.runs.runs as rr
    from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
        RESOLUTION_ENGINE_LLM_JUDGE,
        PairResolutionResult,
    )
    from backend.modules.ontology.identity_resolution.outcomes import (
        DISTINCT,
        SAME_ENTITY,
        PairResolution,
    )

    def _default_decider(left: Any, right: Any) -> Any:
        if left.canonical_name == right.canonical_name:
            return PairResolution(SAME_ENTITY, 1.0)
        return PairResolution(DISTINCT, 0.0)

    def _install(decider: Any = None) -> Any:
        chosen = decider or _default_decider

        def _fake_judge(
            session: Any,
            *,
            entities: list,
            pair_keys: set,
            on_scored: Any = None,
            checkpoint_store: Any = None,
            tenant_id: Any = None,
        ) -> PairResolutionResult:
            by_id = {str(entity.id): entity for entity in entities}
            outcomes = {}
            for key in pair_keys:
                left_id, right_id = key.split(":")
                outcomes[key] = chosen(by_id[left_id], by_id[right_id])
                if on_scored is not None:
                    # Mirror the real judge: one progress callback per adjudicated
                    # pair, so progress-enabled runs exercise the same accounting.
                    on_scored(1)
            return PairResolutionResult(
                outcomes=outcomes, scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE
            )

        monkeypatch.setattr(rr, "adjudicator_available", lambda session: True)
        monkeypatch.setattr(cc, "run_llm_judge_pair_scores", _fake_judge)
        return _fake_judge

    return _install
