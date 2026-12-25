"""A coalesced HTTP page cannot retain a revoked project grant."""

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from backend.api.ontology import cohort_singleflight, entity_batch, entity_query
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.modules.permissions import add_member, remove_member
from backend.tests.conftest import _token_for
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, URL, Harness
from backend.tests.integration.tabular.test_read_cache_page import _get, _seed

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_page_waiter_cannot_read_after_membership_is_removed(
    app, db_session, project, normal_user, monkeypatch
):
    # The shared test app omits this production middleware; install it explicitly.
    app.add_middleware(AuthzMemoMiddleware)
    _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    started, waiting, release = Event(), Event(), Event()
    original_compute = entity_query.compute_entity_page

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return original_compute(*args, **kwargs)

    monkeypatch.setattr(cohort_singleflight, "Future", TrackingFuture)
    monkeypatch.setattr(entity_query, "compute_entity_page", blocked)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(_get, client, project, as_user=normal_user)
        assert started.wait(10)
        viewer = pool.submit(_get, client, project, as_user=normal_user)
        try:
            assert waiting.wait(10)
            assert remove_member(db_session, project_id=project.id, user_id=normal_user.id)
            db_session.commit()
        finally:
            release.set()
        assert leader.result().status_code == 200
        assert viewer.result().status_code == 404


def test_cohort_waiter_cannot_read_after_membership_is_removed(
    app, db_session, project, normal_user, monkeypatch
):
    app.add_middleware(AuthzMemoMiddleware)
    person = _seed(db_session, project)["Ada"]
    # The stubs answer with this record's id after the reader's membership is gone.
    db_session.refresh(person)
    db_session.expunge(person)
    Harness(monkeypatch, person)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    started, waiting, release = Event(), Event(), Event()
    original_read = entity_batch.read_timeseries_summary_cohort

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return original_read(*args, **kwargs)

    monkeypatch.setattr(cohort_singleflight, "Future", TrackingFuture)
    monkeypatch.setattr(entity_batch, "read_timeseries_summary_cohort", blocked)

    def read(client):
        return client.post(
            URL,
            params={"project_id": str(project.id)},
            json=BODY,
            headers={"Authorization": f"Bearer {_token_for(normal_user)}"},
        )

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(read, client)
        assert started.wait(10)
        viewer = pool.submit(read, client)
        try:
            assert waiting.wait(10)
            assert remove_member(db_session, project_id=project.id, user_id=normal_user.id)
            db_session.commit()
        finally:
            release.set()
        assert leader.result().status_code == 200
        assert viewer.result().status_code == 404
