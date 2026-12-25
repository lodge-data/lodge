"""Recomputing stored responses after their data changed, with no caller.

The refresher exists so that a data change does not hand the next visitor a miss.
Each test pins one of the conditions that make that safe: only stale entries of
quiet, still caller-invariant projects are recomputed, with exactly the capability
class of the entry, as the system, in a bounded and load-aware way.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.api.ontology import entity_page_compute, read_cache_refresh
from backend.api.ontology.entity_read_recorder import REFRESH_EVENT, REFRESH_REASON, SYSTEM_ACTOR
from backend.config import settings
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.read_cache.fence import capability_class
from backend.modules.ontology.read_cache.identity import etag_matches
from backend.tests.integration.tabular.test_read_cache_invariance import _restrict
from backend.tests.integration.tabular.test_read_cache_page import _get, _seed
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def computations(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """One entry per time a page was computed rather than served from stored bytes."""
    calls: list[str] = []
    original = EntityVisibility.page

    def counted(self: EntityVisibility, **kwargs: Any):
        calls.append("page")
        return original(self, **kwargs)

    monkeypatch.setattr(EntityVisibility, "page", counted)
    return calls


_HOST_BUSY = read_cache_refresh.host_busy
_PROJECT_IS_QUIET = read_cache_refresh.project_is_quiet


@pytest.fixture(autouse=True)
def quiet_projects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat every project as quiet and the host as idle unless a test says otherwise."""
    monkeypatch.setattr(settings, "read_cache_refresh_quiet_seconds", 1)
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda _session: False)
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", lambda _s, _p: True)


def _specs() -> list[dict[str, Any]]:
    return store.recent_specs(within_seconds=3_600, limit=50)


def _change_data(db_session: Session, project: Project, name: str = "Newcomer") -> None:
    db_session.add(
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="player",
            canonical_name=name,
            properties={"position": "G", "rating": 0.1},
            context_summary="",
        )
    )
    db_session.flush()
    commit_boundary(db_session)


def _refresh(db_session: Session, project: Project) -> dict[str, int]:
    return read_cache_refresh.refresh_project(db_session, project.id, _specs())


def test_a_changed_page_is_recomputed_so_the_next_visitor_hits(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)
    first = _get(admin_client, project)
    assert computations == ["page"]
    _change_data(db_session, project)

    outcomes = _refresh(db_session, project)
    visitor = _get(admin_client, project)

    assert outcomes == {read_cache_refresh.REFRESHED: 1}
    assert computations == ["page", "page"], "the refresher computed once, the visitor did not"
    assert visitor.status_code == 200
    assert "Newcomer" in [row["canonical_name"] for row in visitor.json()["items"]]
    assert visitor.headers["etag"] != first.headers["etag"]


def test_the_recomputed_bytes_are_those_a_visitor_would_have_computed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    _change_data(db_session, project)
    _refresh(db_session, project)
    refreshed = _get(admin_client, project)

    with monkeypatch.context() as patch:
        patch.setattr(settings, "read_cache_enabled", False)
        computed = _get(admin_client, project)

    assert refreshed.content == computed.content


def test_a_current_entry_is_not_recomputed(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)

    outcomes = _refresh(db_session, project)

    assert outcomes == {read_cache_refresh.CURRENT: 1}
    assert computations == ["page"]


def test_the_stored_spec_names_the_request_and_nobody_who_made_it(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)

    (spec,) = _specs()

    assert set(spec) == {
        "surface",
        "project_id",
        "tenant_id",
        "branch_id",
        "capability_class",
        "entity_type",
        "request",
        "fence",
        "identity",
    }
    dumped = json.dumps(spec)
    for forbidden in (str(admin_user.id), admin_user.email, "Bearer", "authorization"):
        assert forbidden not in dumped
    assert spec["capability_class"] == list(capability_class(frozenset(spec["capability_class"])))


def test_the_refresh_runs_with_no_caller_identity(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    (spec,) = _specs()
    _change_data(db_session, project)
    seen: dict[str, Any] = {}
    original = entity_page_compute.compute_entity_page

    def spy(session, query, **kwargs):
        seen.update(kwargs)
        return original(session, query, **kwargs)

    monkeypatch.setattr(read_cache_refresh, "compute_entity_page", spy)

    _refresh(db_session, project)

    # Nothing about who asked is replayed: the fence proved the project has no
    # access tuple, so row-level security and the operation gates see no caller.
    assert seen == {"project_id": project.id, "tenant_id": project.tenant_id}
    assert spec["capability_class"] is not None


def test_a_refresh_is_audited_against_the_system_actor_with_its_reason(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    _change_data(db_session, project)

    _refresh(db_session, project)

    rows = db_session.exec(select(AuditLog).where(AuditLog.event_type == REFRESH_EVENT)).all()
    assert len(rows) == 1
    event = rows[0]
    assert event.actor_user_id is None
    assert event.actor_email == SYSTEM_ACTOR
    assert event.target_id == str(project.id)
    assert event.details["reason"] == REFRESH_REASON
    assert event.details["surface"] == "ontology.page_entities"
    assert event.details["entity_count"] > 0


def test_a_project_that_changed_a_moment_ago_is_left_alone(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    _change_data(db_session, project)
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", _PROJECT_IS_QUIET)
    monkeypatch.setattr(settings, "read_cache_refresh_quiet_seconds", 3_600)
    computations.clear()

    assert _refresh(db_session, project) == {"not_quiet": 1}
    assert computations == []

    # The same project, long after its last change.
    db_session.execute(
        text("UPDATE read_cache_changes SET created_at = now() - interval '2 hours'")
    )

    assert _refresh(db_session, project) == {read_cache_refresh.REFRESHED: 1}


def test_a_busy_host_defers_the_refresh(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    _change_data(db_session, project)
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda _session: True)
    computations.clear()

    assert _refresh(db_session, project) == {"busy": 1}
    assert computations == []


def test_the_host_is_busy_when_the_load_or_the_database_is_over_its_limits(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(read_cache_refresh, "host_busy", _HOST_BUSY)
    monkeypatch.setattr(settings, "read_cache_refresh_max_load_per_cpu", 0.5)
    monkeypatch.setattr(read_cache_refresh.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(read_cache_refresh.os, "getloadavg", lambda: (3.0, 0.0, 0.0))
    assert read_cache_refresh.host_busy(db_session) is True

    monkeypatch.setattr(read_cache_refresh.os, "getloadavg", lambda: (0.4, 0.0, 0.0))
    monkeypatch.setattr(settings, "read_cache_refresh_max_active_queries", 1_000)
    assert read_cache_refresh.host_busy(db_session) is False

    monkeypatch.setattr(read_cache_refresh, "_ACTIVE_SQL", text("SELECT 99"))
    monkeypatch.setattr(settings, "read_cache_refresh_max_active_queries", 12)
    assert read_cache_refresh.host_busy(db_session) is True

    monkeypatch.setattr(settings, "read_cache_refresh_max_active_queries", 100)
    assert read_cache_refresh.host_busy(db_session) is False


def test_at_most_k_entries_are_recomputed_most_recently_hit_first(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Exercise exact hit order, independently of the normal minute touch throttle.
    monkeypatch.setattr(settings, "read_cache_touch_seconds", 0)
    _seed(db_session, project)
    for limit in (10, 20, 30):
        _get(admin_client, project, limit=limit)
        time.sleep(0.01)
    _get(admin_client, project, limit=10)  # the first becomes the most recent
    _change_data(db_session, project)
    monkeypatch.setattr(settings, "read_cache_refresh_per_project", 2)
    computations.clear()
    order = [spec["request"]["effective_limit"] for spec in _specs()]
    assert order[0] == 10

    outcomes = _refresh(db_session, project)

    assert outcomes[read_cache_refresh.REFRESHED] == 2
    assert len(computations) == 2
    remaining = [
        spec["request"]["effective_limit"]
        for spec in _specs()
        if spec["fence"] != _specs()[0]["fence"]
    ]
    assert remaining == [order[2]]


def test_a_project_that_became_caller_dependent_is_not_precomputed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
) -> None:
    players = _seed(db_session, project)
    _get(admin_client, project)
    _restrict(db_session, project, players["Ada"].id)
    commit_boundary(db_session)
    computations.clear()

    outcomes = _refresh(db_session, project)

    assert outcomes == {read_cache_refresh.DROPPED: 1}
    assert computations == []
    assert _specs() == []
    assert not [key for key in store.write_client().keys("*") if b":e:" in key]


def test_a_spec_that_no_longer_validates_is_dropped_not_retried(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    (spec,) = _specs()
    spec["request"]["order_by"] = "no_such_property_or_column:sideways"
    _change_data(db_session, project)

    outcomes = read_cache_refresh.refresh_project(db_session, project.id, [spec])

    assert outcomes == {read_cache_refresh.DROPPED: 1}
    assert _specs() == []


def test_a_failing_entry_backs_off_and_the_others_still_refresh(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    _get(admin_client, project, limit=10)
    time.sleep(0.01)
    _get(admin_client, project, limit=20)
    _change_data(db_session, project)
    original = read_cache_refresh.compute_entity_page
    calls: list[int] = []

    def flaky(session, query, **kwargs):
        calls.append(query.effective_limit)
        if query.effective_limit == 20:
            raise RuntimeError("boom")
        return original(session, query, **kwargs)

    monkeypatch.setattr(read_cache_refresh, "compute_entity_page", flaky)
    # The failure is in Python, so the shared test transaction has nothing to roll back.
    monkeypatch.setattr(db_session, "rollback", lambda: None)

    outcomes = _refresh(db_session, project)

    assert outcomes == {read_cache_refresh.FAILED: 1, read_cache_refresh.REFRESHED: 1}
    assert [spec["request"]["effective_limit"] for spec in _specs()] == [10]


def test_a_deploy_does_not_empty_the_cache(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    first = _get(admin_client, project)
    monkeypatch.setattr(settings, "git_sha", "a-new-deployment", raising=False)
    store._touched.clear()

    second = _get(admin_client, project)

    assert second.content == first.content
    assert etag_matches(second.headers["etag"], first.headers["etag"])
    assert computations == ["page"]


def test_a_change_to_another_project_leaves_this_projects_entry_valid(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    db_session.execute(
        text("INSERT INTO read_cache_changes (project_id) VALUES (:other)"), {"other": uuid.uuid4()}
    )
    commit_boundary(db_session)

    _get(admin_client, project)

    assert computations == ["page"]


def test_the_scheduler_queues_one_job_per_project_and_holds_a_lease(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.ops.tasks.system.read_cache_refresh import run_scheduled_read_cache_refresh
    from backend.workers import read_cache_refresh as worker

    _seed(db_session, project)
    _get(admin_client, project, limit=10)
    _get(admin_client, project, limit=20)
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        worker.refresh_read_cache_project,
        "send_with_options",
        lambda **kwargs: sent.append(kwargs),
    )

    assert run_scheduled_read_cache_refresh(db_session) == 1
    assert run_scheduled_read_cache_refresh(db_session) == 0, "a job is already in flight"

    (message,) = sent
    project_id, branch_id, members = message["args"]
    assert project_id == str(project.id) and branch_id is None
    assert len(members) == 2
    assert message["tenant_id"] == str(project.tenant_id)

    store.release_lease(worker.lease_scope(project_id, branch_id))

    assert run_scheduled_read_cache_refresh(db_session) == 1


def test_the_scheduler_does_nothing_when_the_cache_is_off(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.ops.tasks.system.read_cache_refresh import run_scheduled_read_cache_refresh

    _seed(db_session, project)
    _get(admin_client, project)
    monkeypatch.setattr(settings, "read_cache_enabled", False)

    assert run_scheduled_read_cache_refresh(db_session) == 0


def test_the_scheduler_hands_over_at_most_the_configured_number_of_projects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    specs = [
        {"project_id": str(uuid.uuid4()), "branch_id": None, "tenant_id": None, "identity": str(i)}
        for i in range(5)
    ]

    groups = read_cache_refresh.candidate_groups(specs, limit=2)

    assert [str(group[0]) for group in groups] == [spec["project_id"] for spec in specs[:2]]


def test_the_worker_releases_its_lease_and_forgets_entries_of_an_inactive_branch(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.tests.support.main_membership import create_branch
    from backend.workers import read_cache_refresh as worker

    _seed(db_session, project)
    branch = create_branch(db_session, project, "Draft")
    commit_boundary(db_session)
    with selected_branch_scope(branch.id):
        _get(admin_client, project)
    branch.status = "archived"
    db_session.add(branch)
    db_session.commit()
    (spec,) = _specs()
    scope = worker.lease_scope(str(project.id), str(branch.id))
    assert store.acquire_lease(scope, seconds=60)

    with selected_branch_scope(branch.id):
        worker.refresh_read_cache_project.fn(str(project.id), str(branch.id), [spec])

    assert _specs() == []
    assert store.acquire_lease(scope, seconds=60), "the lease was released"
