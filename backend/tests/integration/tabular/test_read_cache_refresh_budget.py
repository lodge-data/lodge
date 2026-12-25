"""Background page and cohort computations stop at the foreground read budget."""

from __future__ import annotations

import time

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.api.ontology import entity_cohort_sources, read_cache_refresh
from backend.api.ontology.entity_read_recorder import REFRESH_EVENT
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.audit.logs import AuditLog
from backend.tests.integration.tabular.test_read_cache_cohort import Harness, _post
from backend.tests.integration.tabular.test_read_cache_page import _get, _seed
from backend.tests.integration.tabular.test_read_cache_refresh import _change_data, _specs
from backend.tests.support.guest_access import owner_role

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def bounded_idle_refresh(monkeypatch):
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda _session: False)
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", lambda _s, _p: True)
    monkeypatch.setattr(read_cache_refresh, "READ_BUDGET_SECONDS", 0.5)


def _assert_slow_computation_stops(db_session, project, monkeypatch, computation):
    entered = []
    stored = []
    original = getattr(read_cache_refresh, computation)

    def slow(*args, **kwargs):
        entered.append(True)
        session = args[0] if args else kwargs["session"]
        session.execute(text("SELECT pg_sleep(2)"))
        return original(*args, **kwargs)

    monkeypatch.setattr(read_cache_refresh, computation, slow)
    monkeypatch.setattr(read_cache_refresh, "_store", lambda *a, **k: stored.append(True))
    started = time.monotonic()

    # The fixture's owner role allows the real input fence to inspect the seeded project.
    with owner_role(db_session), tenant_scope(project.tenant_id):
        outcomes = read_cache_refresh.refresh_project(db_session, project.id, _specs())

    assert entered, "the budget must reach the real background computation"
    assert outcomes == {read_cache_refresh.FAILED: 1}
    assert time.monotonic() - started < 1.5
    assert not stored
    assert not db_session.exec(select(AuditLog).where(AuditLog.event_type == REFRESH_EVENT)).all()
    assert db_session.scalar(text("SELECT 1")) == 1, "the timed-out transaction was rolled back"


def test_background_page_query_is_canceled_at_the_read_budget(
    admin_client, db_session, project, monkeypatch
):
    _seed(db_session, project)
    assert _get(admin_client, project).status_code == 200
    _change_data(db_session, project)

    _assert_slow_computation_stops(db_session, project, monkeypatch, "compute_entity_page")


def test_background_cohort_query_is_canceled_at_the_read_budget(
    admin_client, db_session, project, monkeypatch
):
    person = _seed(db_session, project)["Ada"]
    harness = Harness(monkeypatch, person)
    source = (person.id, person.id, person.id)
    monkeypatch.setattr(
        entity_cohort_sources, "read_cached_cohort_sources", lambda *a, **k: [source]
    )
    assert _post(admin_client, project).status_code == 200
    harness.revision = "changed-summary-revision"

    _assert_slow_computation_stops(
        db_session, project, monkeypatch, "read_timeseries_summary_cohort"
    )
