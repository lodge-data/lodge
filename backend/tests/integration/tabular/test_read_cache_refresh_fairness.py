"""Recent cache reads progress across bounded refresh windows and busy leases."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest

from backend.api.ontology import read_cache_refresh
from backend.config import settings
from backend.core.ops.tasks.system.read_cache_refresh import run_scheduled_read_cache_refresh
from backend.modules.asset_graph.assets import entity_brief_refresh
from backend.modules.ontology.read_cache import refresh_rotation, store
from backend.workers import read_cache_refresh as worker

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("read_cache_redis")]


def _seed(projects: list[tuple[uuid.UUID, int]]) -> set[str]:
    identities: set[str] = set()
    index = 0
    for project, count in projects:
        for _ in range(count):
            identity = f"page-{index:04d}"
            assert store.write_entry(
                identity=identity,
                fence="1.1|",
                etag='"e"',
                details={},
                gzip_body=b"x",
                spec={"project_id": str(project), "branch_id": None, "tenant_id": None},
            )
            identities.add(identity)
            index += 1
    # Stable, distinct scores make rank windows reproducible.
    now = time.time()
    store.write_client().zadd(
        store._LRU_KEY, {identity: now - index for index, identity in enumerate(sorted(identities))}
    )
    return identities


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[list[dict[str, Any]]]:
    sent: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(entity_brief_refresh, "enqueue_due_brief_refreshes", lambda _s: 0)
    monkeypatch.setattr(store, "acquire_lease", lambda *_a, **_k: True)
    monkeypatch.setattr(
        worker.refresh_read_cache_project,
        "send_with_options",
        lambda **kwargs: sent.append(kwargs["args"][2]),
    )
    return sent


def test_one_project_reaches_all_85_recent_entries_with_the_existing_work_cap(monkeypatch):
    project = uuid.uuid4()
    identities = _seed([(project, 85)])
    sent = _capture(monkeypatch)
    refreshed: list[str] = []
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", lambda *_a: True)
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda *_a: False)

    def refresh_one(_session, spec):
        refreshed.append(spec["identity"])
        return read_cache_refresh.REFRESHED

    def run_worker(**kwargs):
        batch = kwargs["args"][2]
        sent.append(batch)
        read_cache_refresh.refresh_project(None, project, batch)  # type: ignore[arg-type]

    monkeypatch.setattr(read_cache_refresh, "refresh_one", refresh_one)
    monkeypatch.setattr(worker.refresh_read_cache_project, "send_with_options", run_worker)

    for _ in range(22):
        assert run_scheduled_read_cache_refresh(None) == 1  # type: ignore[arg-type]

    assert all(len(batch) <= 16 for batch in sent)
    assert len(refreshed) <= 22 * settings.read_cache_refresh_per_project
    assert set(refreshed) == identities


def test_windows_reach_every_entry_across_projects(monkeypatch):
    identities = _seed([(uuid.uuid4(), 200), (uuid.uuid4(), 200)])
    sent = _capture(monkeypatch)

    for _ in range(120):
        run_scheduled_read_cache_refresh(None)  # type: ignore[arg-type]

    assert all(len(batch) <= 16 for batch in sent)
    assert {spec["identity"] for batch in sent for spec in batch[:4]} == identities


def test_busy_project_does_not_lose_its_window(monkeypatch):
    identities = _seed([(uuid.uuid4(), 170)])
    sent = _capture(monkeypatch)
    busy = False
    monkeypatch.setattr(store, "acquire_lease", lambda *_a, **_k: not busy)

    assert run_scheduled_read_cache_refresh(None) == 1  # type: ignore[arg-type]
    assert refresh_rotation.current_window() == 1
    busy = True
    for _ in range(3):
        assert run_scheduled_read_cache_refresh(None) == 0  # type: ignore[arg-type]
        assert refresh_rotation.current_window() == 1
    busy = False
    assert run_scheduled_read_cache_refresh(None) == 1  # type: ignore[arg-type]
    assert refresh_rotation.current_window() == 2
    assert len({spec["identity"] for batch in sent for spec in batch}) > 16
    assert all(spec["identity"] in identities for batch in sent for spec in batch)


def test_more_projects_than_the_tick_limit_all_get_a_turn(monkeypatch):
    projects = [(uuid.uuid4(), 1) for _ in range(12)]
    identities = _seed(projects)
    sent = _capture(monkeypatch)
    monkeypatch.setattr(settings, "read_cache_refresh_projects_per_tick", 2)

    for _ in range(6):
        assert run_scheduled_read_cache_refresh(None) == 2  # type: ignore[arg-type]

    assert {spec["identity"] for batch in sent for spec in batch} == identities
    assert refresh_rotation.current_window() == 1


def test_busy_groups_do_not_block_other_projects_in_the_same_window(monkeypatch):
    projects = [(uuid.uuid4(), 1) for _ in range(4)]
    _seed(projects)
    sent = _capture(monkeypatch)
    monkeypatch.setattr(settings, "read_cache_refresh_projects_per_tick", 2)
    busy_scope = worker.lease_scope(str(projects[0][0]), None)
    monkeypatch.setattr(store, "acquire_lease", lambda scope, **_k: scope != busy_scope)

    for _ in range(4):
        run_scheduled_read_cache_refresh(None)  # type: ignore[arg-type]

    assert {spec["project_id"] for batch in sent for spec in batch} == {
        str(project) for project, _ in projects[1:]
    }
    assert refresh_rotation.current_window() == 0


def test_enqueue_failure_keeps_the_window_and_releases_the_lease(monkeypatch):
    _seed([(uuid.uuid4(), 20)])
    sent = _capture(monkeypatch)
    released: list[str] = []
    failed: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(store, "release_lease", released.append)

    def fail(**kwargs):
        failed.append(kwargs["args"][2])
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(worker.refresh_read_cache_project, "send_with_options", fail)
    with pytest.raises(RuntimeError, match="queue unavailable"):
        run_scheduled_read_cache_refresh(None)  # type: ignore[arg-type]
    assert len(released) == 1
    assert refresh_rotation.current_window() == 0
    assert refresh_rotation.completed_groups(0) == set()
    monkeypatch.setattr(
        worker.refresh_read_cache_project,
        "send_with_options",
        lambda **kwargs: sent.append(kwargs["args"][2]),
    )
    assert run_scheduled_read_cache_refresh(None) == 1  # type: ignore[arg-type]
    assert [spec["identity"] for spec in sent[0]] == [spec["identity"] for spec in failed[0]]


def test_unavailable_cursor_does_not_apply_progress_from_an_unknown_window(monkeypatch):
    project = uuid.uuid4()
    _seed([(project, 1)])
    sent = _capture(monkeypatch)
    assert refresh_rotation.mark_completed(0, [worker.lease_scope(str(project), None)])
    monkeypatch.setattr(refresh_rotation, "current_window", lambda: None)

    assert run_scheduled_read_cache_refresh(None) == 1  # type: ignore[arg-type]
    assert len(sent) == 1


def test_enqueue_failure_preserves_groups_already_queued(monkeypatch):
    projects = [(uuid.uuid4(), 1), (uuid.uuid4(), 1)]
    _seed(projects)
    _capture(monkeypatch)
    queued: list[str] = []

    def send(**kwargs):
        project_id = kwargs["args"][0]
        if queued:
            raise RuntimeError("queue unavailable")
        queued.append(project_id)

    monkeypatch.setattr(worker.refresh_read_cache_project, "send_with_options", send)
    monkeypatch.setattr(store, "release_lease", lambda _scope: None)
    with pytest.raises(RuntimeError, match="queue unavailable"):
        run_scheduled_read_cache_refresh(None)  # type: ignore[arg-type]
    assert refresh_rotation.current_window() == 0
    assert refresh_rotation.completed_groups(0) == {worker.lease_scope(queued[0], None)}


def test_window_advance_is_atomic_and_cursor_keys_expire(read_cache_redis):
    assert refresh_rotation.current_window() == 0
    assert refresh_rotation.mark_completed(0, ["refresh:project:main"])
    assert refresh_rotation.advance_window(0)
    assert not refresh_rotation.advance_window(0)
    assert refresh_rotation.current_window() == 1
    assert refresh_rotation.completed_groups(0) == set()
    assert 0 < read_cache_redis.ttl(refresh_rotation._WINDOW_CURSOR) <= 86_400
    assert refresh_rotation.next_rotation("test") == 0
    assert refresh_rotation.next_rotation("test") == 1
    assert 0 < read_cache_redis.ttl(f"{store._PREFIX}:refresh-rotation:test") <= 86_400


def test_concurrent_schedulers_advance_a_window_only_once(read_cache_redis):
    barrier = Barrier(2)

    def advance():
        barrier.wait(timeout=5)
        return refresh_rotation.advance_window(0)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result() for future in [pool.submit(advance), pool.submit(advance)]]
    assert sorted(results) == [False, True]
    assert refresh_rotation.current_window() == 1


def test_late_progress_from_a_previous_pass_cannot_skip_a_project(monkeypatch):
    project = uuid.uuid4()
    _seed([(project, 1)])
    sent = _capture(monkeypatch)
    assert run_scheduled_read_cache_refresh(None) == 1  # type: ignore[arg-type]
    assert refresh_rotation.current_window() == 1

    # A slow scheduler from pass zero records its completed enqueue after pass one starts.
    assert refresh_rotation.mark_completed(0, [worker.lease_scope(str(project), None)])
    assert run_scheduled_read_cache_refresh(None) == 1  # type: ignore[arg-type]
    assert len(sent) == 2


def test_rank_windows_ignore_expired_and_failed_entries(read_cache_redis):
    identities = _seed([(uuid.uuid4(), 6)])
    read_cache_redis.zadd(store._LRU_KEY, {"page-0005": time.time() - 10_000})
    store.mark_refresh_failed("page-0004")

    seen = set()
    for rotation in range(3):
        specs, window = refresh_rotation.recent_specs(
            within_seconds=3_600, limit=2, rotation=rotation
        )
        assert window == rotation
        seen.update(spec["identity"] for spec in specs)
    assert seen == identities - {"page-0004", "page-0005"}
