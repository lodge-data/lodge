"""Concurrent page misses share work only after each reader is reauthorized."""

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

import pytest
from fastapi import HTTPException

from backend.api.ontology import cohort_singleflight, entity_query, page_distributed_flight
from backend.tests.integration.tabular.test_read_cache_page import _get, _seed

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_page_route_coordinates_only_a_cache_miss(admin_client, db_session, project, monkeypatch):
    _seed(db_session, project)
    claims = []
    original = page_distributed_flight.claim

    def claim(identity, fence):
        claims.append((identity, fence))
        return original(identity, fence)

    monkeypatch.setattr(page_distributed_flight, "claim", claim)
    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert len(claims) == 1


def _block_first_page(monkeypatch):
    started, waiting, release = Event(), Event(), Event()
    original = entity_query.compute_entity_page
    calls = []

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    def blocked(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            started.set()
            assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(cohort_singleflight, "Future", TrackingFuture)
    monkeypatch.setattr(entity_query, "compute_entity_page", blocked)
    return started, waiting, release, calls


def test_concurrent_cold_pages_share_work_and_each_records_disclosure(
    admin_client, db_session, project, monkeypatch
):
    _seed(db_session, project)
    started, waiting, release, calls = _block_first_page(monkeypatch)
    recorded = []
    original_record = entity_query.record_entity_content_disclosure

    def record(*args, **kwargs):
        original_record(*args, **kwargs)
        recorded.append(kwargs["details"])

    monkeypatch.setattr(entity_query, "record_entity_content_disclosure", record)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_get, admin_client, project, ignored_nonce="one")
        try:
            assert started.wait(10)
            second = pool.submit(_get, admin_client, project, ignored_nonce="two")
            assert waiting.wait(10)
        finally:
            release.set()
        first_response, second_response = first.result(), second.result()
    assert first_response.status_code == second_response.status_code == 200
    assert first_response.content == second_response.content
    assert len(calls) == 1
    assert len(recorded) == 2


def test_waiting_page_reader_is_reauthorized_before_shared_data(
    admin_client, db_session, project, monkeypatch
):
    _seed(db_session, project)
    started, waiting, release, calls = _block_first_page(monkeypatch)
    revoked = Event()
    original_verify = entity_query.verify_project_capability

    def verify(*args, **kwargs):
        if revoked.is_set():
            raise HTTPException(status_code=403, detail="Access revoked")
        return original_verify(*args, **kwargs)

    monkeypatch.setattr(entity_query, "verify_project_capability", verify)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_get, admin_client, project)
        try:
            assert started.wait(10)
            second = pool.submit(_get, admin_client, project)
            assert waiting.wait(10)
            revoked.set()
        finally:
            release.set()
        first_response, second_response = first.result(), second.result()
    assert first_response.status_code == 200
    assert second_response.status_code == 403
    assert len(calls) == 1


def test_distinct_pages_do_not_wait_for_or_share_each_others_results(
    admin_client, db_session, project, monkeypatch
):
    _seed(db_session, project)
    started, _, release, calls = _block_first_page(monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_get, admin_client, project)
        try:
            assert started.wait(10)
            second = pool.submit(_get, admin_client, project, order_by="name")
            second_response = second.result(timeout=10)
        finally:
            release.set()
        first_response = first.result()
    assert first_response.status_code == second_response.status_code == 200
    assert first_response.headers["etag"] != second_response.headers["etag"]
    assert len(calls) == 2


def test_a_failed_leader_releases_the_waiting_page_reader(
    admin_client, db_session, project, monkeypatch
):
    _seed(db_session, project)
    started, waiting, release, calls = _block_first_page(monkeypatch)
    blocked = entity_query.compute_entity_page

    def fail_first(*args, **kwargs):
        if not calls:
            started.set()
            assert release.wait(10)
            calls.append(1)
            raise RuntimeError("page computation failed")
        return blocked(*args, **kwargs)

    monkeypatch.setattr(entity_query, "compute_entity_page", fail_first)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_get, admin_client, project)
        try:
            assert started.wait(10)
            second = pool.submit(_get, admin_client, project)
            assert waiting.wait(10)
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="page computation failed"):
            first.result()
        second_response = second.result()
    assert second_response.status_code == 200
    assert len(calls) == 2
