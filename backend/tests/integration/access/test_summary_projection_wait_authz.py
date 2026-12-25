"""HTTP admission is rechecked after a cold summary projection wait."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from backend.api.ontology import entity_batch
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.modules.ontology.timeseries import summary_projection_wait
from backend.modules.permissions import add_member, remove_member
from backend.tests.conftest import _token_for
from backend.tests.integration.tabular.test_read_cache_cohort import BODY, URL, Harness
from backend.tests.integration.tabular.test_read_cache_page import _seed

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_cold_summary_waiter_cannot_read_after_membership_is_removed(
    app, db_session, project, normal_user, monkeypatch
):
    app.add_middleware(AuthzMemoMiddleware)
    person = _seed(db_session, project)["Ada"]
    Harness(monkeypatch, person)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    waiting, release = Event(), Event()

    def cold(*_args, **_kwargs):
        raise summary_projection_wait.SummaryProjectionCold(object())

    async def complete(_context):
        waiting.set()
        assert await asyncio.to_thread(release.wait, 10)
        return True

    monkeypatch.setattr(entity_batch, "read_timeseries_summary_cohort", cold)
    monkeypatch.setattr(summary_projection_wait, "wait_for_summary_projection", complete)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(
            client.post,
            URL,
            params={"project_id": str(project.id)},
            json=BODY,
            headers={"Authorization": f"Bearer {_token_for(normal_user)}"},
        )
        try:
            assert waiting.wait(10)
            assert remove_member(db_session, project_id=project.id, user_id=normal_user.id)
            db_session.commit()
        finally:
            release.set()
        assert request.result().status_code == 404
