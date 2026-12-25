"""API-test fixtures.

Managed-pipeline runs are dispatched to the dramatiq worker in production
(fail-closed; see ``backend/workers/managed_pipelines.py``). The hermetic
suite runs no broker, so the enqueue hook is stubbed to a no-op: POST run
endpoints return the pending snapshot (matching the production contract),
and tests that assert on executed state advance explicitly via
``_advance_run_for_assertions`` and re-read the run.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.conftest import _token_for
from backend.tests.support.geo_seed_helpers import bind_facility_type
from backend.tests.support.model_runner_fixtures import fake_jobs  # noqa: F401 - fixture export


@pytest.fixture(autouse=True)
def _model_bundle_jobs_run_after_requests(request, monkeypatch: pytest.MonkeyPatch) -> None:
    """Collect model bundle job offers so tests deliver them to the real worker.

    Only database-backed tests can run the worker; see ``support/model_bundle_jobs.py``.
    """
    if "db_session" not in request.fixturenames:
        return
    from backend.tests.support.model_bundle_jobs import install_bundle_job_worker

    install_bundle_job_worker(
        monkeypatch,
        request.getfixturevalue("db_session"),
        request.getfixturevalue("session_factory"),
    )


@pytest.fixture
def metered_app(app: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The test app with the middleware public apps rely on in production.

    The metering middleware releases admission slots (without it every public
    request would keep its slot for the whole test); the public-app CORS layer
    answers external apps' cross-origin requests.

    Admission's maintenance task is not started. It wakes every second on the
    client's event loop and flushes usage through the control session, which in
    this harness is the one savepoint session the test and every request share.
    A wake that lands while a request or the test is using that session commits
    it from another thread. Production gives each caller its own session.
    """
    from backend.api.public_apps.cors import PublicAppCorsMiddleware
    from backend.core.middleware.resource_metering import ResourceMeteringMiddleware
    from backend.modules.metering.request_admission import admission

    monkeypatch.setattr(admission, "_ensure_maintenance", lambda: None)

    app.add_middleware(ResourceMeteringMiddleware)
    app.add_middleware(PublicAppCorsMiddleware)
    return app


@pytest.fixture
def publisher(metered_app: Any, admin_user: User) -> Iterator[TestClient]:
    """A signed-in administrator who publishes apps and registers them."""
    with TestClient(metered_app) as client:
        client.headers.update({"Authorization": f"Bearer {_token_for(admin_user)}"})
        yield client


@pytest.fixture
def visitor(metered_app: Any) -> Iterator[TestClient]:
    """A client with no Lodge credential: a public app's visitor."""
    with TestClient(metered_app) as client:
        yield client


@pytest.fixture
def facility_geo_binding(
    db_session: Session, project: Project
) -> Callable[..., EntityTypeDefinition]:
    """Bind the ``facility`` type for this project.

    Every geographic route joins the type registry, so a placement whose
    binding is not visible to the caller is not a row the caller gets back.
    Seeding the definition is what makes these fixtures the shape production
    produces. Each module states the binding it means -- lat/lon for region
    select, WKT for footprints -- because that is the difference between the
    two, and inferring it would hide it.

    The branch half of the same rule is exercised in
    ``tests/unit/test_network_geo_branch_visibility``, because a request
    carries no checked-out branch to vary.
    """

    def bind(
        geo_binding: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> EntityTypeDefinition:
        return bind_facility_type(db_session, project, geo_binding=geo_binding, **kwargs)

    return bind


@pytest.fixture(autouse=True)
def stub_managed_pipeline_enqueue(monkeypatch: pytest.MonkeyPatch):
    def _noop_enqueue(
        *,
        run_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        actor_id: uuid.UUID | None = None,
        project_branch_id: uuid.UUID | None = None,
    ) -> None:
        return None

    import backend.api.managed_pipelines.backfills as backfill_routes
    import backend.api.managed_pipelines.runs as run_routes

    monkeypatch.setattr(run_routes, "enqueue_managed_pipeline_advance", _noop_enqueue)
    monkeypatch.setattr(backfill_routes, "enqueue_managed_pipeline_advance", _noop_enqueue)
