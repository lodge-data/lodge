"""Recomputing a stored cohort summary after its data or its summary revision changed."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.ontology import entity_cohort, entity_cohort_sources, read_cache_refresh
from backend.api.ontology.entity_read_recorder import REFRESH_EVENT, REFRESH_REASON
from backend.config import settings
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.read_cache import store
from backend.tests.integration.tabular.test_read_cache_cohort import Harness, _post
from backend.tests.integration.tabular.test_read_cache_invariance import _restrict
from backend.tests.integration.tabular.test_read_cache_page import _seed
from backend.tests.integration.tabular.test_read_cache_refresh import _specs
from backend.tests.support.guest_access import owner_role
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def idle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda _session: False)
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", lambda _s, _p: True)


@pytest.fixture
def cohort(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> tuple[Harness, Entity]:
    """A cohort whose sources are cached, as they are once a visitor has read it."""
    person = _seed(db_session, project)["Ada"]
    harness = Harness(monkeypatch, person)
    source = (uuid.uuid4(), person.id, person.id)
    monkeypatch.setattr(
        entity_cohort_sources, "read_cached_cohort_sources", lambda *a, **k: [source]
    )
    return harness, person


def _refresh(db_session: Session, project: Project) -> dict[str, int]:
    # The maintenance actor uses a system session with a tenant-scoped reader.
    with owner_role(db_session), tenant_scope(project.tenant_id):
        return read_cache_refresh.refresh_project(db_session, project.id, _specs())


def test_a_changed_cohort_is_recomputed_so_the_next_visitor_hits(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    harness, person = cohort
    first = _post(admin_client, project)
    person.canonical_name = "Ada Renamed"
    db_session.add(person)
    db_session.flush()
    commit_boundary(db_session)

    outcomes = _refresh(db_session, project)
    visitor = _post(admin_client, project)

    assert outcomes == {read_cache_refresh.REFRESHED: 1}
    assert harness.reads == 1, "the visitor was served the recomputed bytes"
    assert visitor.json()["items"][0]["entity"]["canonical_name"] == "Ada Renamed"
    assert visitor.headers["etag"] != first.headers["etag"]


@pytest.mark.parametrize("restricted", [False, True])
def test_worker_recomputes_only_caller_invariant_data(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
    monkeypatch: pytest.MonkeyPatch,
    restricted: bool,
) -> None:
    from backend.workers import read_cache_refresh as actor

    harness, person = cohort
    _post(admin_client, project)
    if restricted:
        _restrict(db_session, project, person.id)
    else:
        person.canonical_name = "Ada Renamed"
        db_session.add(person)
        db_session.flush()
    commit_boundary(db_session)
    project_id = str(project.id)

    @contextmanager
    def worker_session():
        from backend.core.middleware.principal_context import get_access_principal

        if get_access_principal() is None:
            with owner_role(db_session):
                yield db_session
        else:
            yield db_session

    monkeypatch.setattr(actor._runtime, "get_session", worker_session)
    with principal_scope(None), tenant_scope(None):
        actor.refresh_read_cache_project.fn(project_id, None, _specs())
    if restricted:
        assert _specs() == []
        assert harness.reads == 1
        return
    visitor = _post(admin_client, project)
    assert visitor.json()["items"][0]["entity"]["canonical_name"] == "Ada Renamed"
    assert harness.reads == 1


def test_a_new_summary_revision_is_recomputed_with_no_data_change(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    harness, _ = cohort
    first = _post(admin_client, project)
    harness.revision = "revision-2"

    outcomes = _refresh(db_session, project)
    visitor = _post(admin_client, project)

    assert outcomes == {read_cache_refresh.REFRESHED: 1}
    assert harness.reads == 1
    assert visitor.headers["etag"] != first.headers["etag"]


def test_the_recomputed_cohort_is_the_one_a_visitor_would_have_computed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, person = cohort
    _post(admin_client, project)
    person.canonical_name = "Ada Renamed"
    db_session.add(person)
    db_session.flush()
    commit_boundary(db_session)
    _refresh(db_session, project)
    refreshed = _post(admin_client, project)

    with monkeypatch.context() as patch:
        patch.setattr(settings, "read_cache_enabled", False)
        computed = _post(admin_client, project)

    assert refreshed.content == computed.content


def test_a_cohort_refresh_is_audited_against_the_system_actor_once(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    harness, _ = cohort
    _post(admin_client, project)
    harness.revision = "revision-2"

    _refresh(db_session, project)

    (event,) = db_session.exec(select(AuditLog).where(AuditLog.event_type == REFRESH_EVENT)).all()
    assert event.actor_user_id is None
    assert event.details["reason"] == REFRESH_REASON
    assert event.details["cohort"] is True


def test_a_summary_that_is_not_built_is_never_built_by_the_refresher(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness, _ = cohort
    _post(admin_client, project)
    harness.revision = "revision-2"
    # Neither a packed projection nor cached sources: discovery would be foreground work.
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_summaries", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(entity_cohort_sources, "read_cached_cohort_sources", lambda *a, **k: None)
    monkeypatch.setattr(
        entity_cohort_sources,
        "discover_cached_cohort_sources",
        lambda *a, **k: pytest.fail("the refresher must not discover sources"),
    )

    outcomes = _refresh(db_session, project)

    assert outcomes == {read_cache_refresh.SKIPPED: 1}
    assert not db_session.exec(select(AuditLog).where(AuditLog.event_type == REFRESH_EVENT)).all()


def test_a_result_built_from_a_stale_projection_is_not_stored_or_audited(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    harness, _ = cohort
    first = _post(admin_client, project)
    harness.revision = "revision-2"
    harness.fresh = False

    outcomes = _refresh(db_session, project)

    assert outcomes == {read_cache_refresh.SKIPPED: 1}
    assert not db_session.exec(select(AuditLog).where(AuditLog.event_type == REFRESH_EVENT)).all()
    harness.fresh = True
    harness.revision = "revision-1"
    again = _post(admin_client, project)
    assert again.headers["etag"].startswith(first.headers["etag"][:-1])


def test_a_cohort_whose_summary_has_no_revision_is_left_to_the_visitor(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    harness, _ = cohort
    _post(admin_client, project)
    harness.revision = None

    assert _refresh(db_session, project) == {read_cache_refresh.SKIPPED: 1}


def test_a_cohort_spec_replays_the_request_it_was_stored_from(
    admin_client: TestClient,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    from backend.tests.integration.tabular.test_read_cache_cohort import BODY

    _post(admin_client, project)

    (spec,) = _specs()

    request: dict[str, Any] = spec["request"]
    assert request["kind"] == "cohort"
    assert request["body"]["cohort"]["entity_type"] == BODY["cohort"]["entity_type"]
    assert request["query"] == [["project_id", str(project.id)]]
    assert store.recent_specs(within_seconds=3_600, limit=5)[0]["identity"] == spec["identity"]


def test_a_cohort_whose_project_gained_an_access_tuple_is_dropped_not_precomputed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    cohort: tuple[Harness, Entity],
) -> None:
    """A response that can now depend on the caller must never be precomputed for nobody."""

    harness, person = cohort
    _post(admin_client, project)
    harness.revision = "revision-2"
    _restrict(db_session, project, person.id)
    commit_boundary(db_session)

    outcomes = _refresh(db_session, project)

    assert outcomes == {read_cache_refresh.DROPPED: 1}
    assert _specs() == []
