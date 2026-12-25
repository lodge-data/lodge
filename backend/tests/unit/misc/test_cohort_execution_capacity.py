from __future__ import annotations

import uuid
from threading import Barrier, BoundedSemaphore, get_ident
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.config import settings
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
)
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.modules.ontology.timeseries import cohort_execution
from backend.modules.permissions.disclosure import is_public_disclosure, public_disclosure

pytestmark = pytest.mark.unit


class _Pool:
    def __init__(self, *, size: int, max_overflow: int) -> None:
        self.size = lambda: size
        self._max_overflow = max_overflow


def _session(*, size: int, max_overflow: int) -> MagicMock:
    pool = _Pool(size=size, max_overflow=max_overflow)
    session = MagicMock()
    session.get_bind.return_value = SimpleNamespace(engine=SimpleNamespace(pool=pool))
    return session


def test_child_sessions_fit_worker_pool_after_actor_sessions() -> None:
    session = _session(size=4, max_overflow=2)

    assert cohort_execution._child_session_slot_count(session) == 2


def test_child_sessions_collapse_when_actor_sessions_fill_pool() -> None:
    session = _session(size=4, max_overflow=0)

    assert cohort_execution._child_session_slot_count(session) == 0


def test_child_sessions_reserve_configured_actor_threads(monkeypatch) -> None:
    monkeypatch.setattr(settings, "worker_threads", 6)
    session = _session(size=4, max_overflow=2)

    assert cohort_execution._child_session_slot_count(session) == 0


def test_child_sessions_keep_the_existing_fanout_cap() -> None:
    session = _session(size=32, max_overflow=8)

    assert cohort_execution._child_session_slot_count(session) == 6


def test_child_session_slots_share_one_budget_per_pool() -> None:
    session = _session(size=4, max_overflow=2)

    first = cohort_execution._child_session_slots(session, 2)
    second = cohort_execution._child_session_slots(session, 2)

    assert first is not None
    assert first is second


def test_parallel_jobs_inherit_their_callers_context(monkeypatch) -> None:
    tenant, branch = uuid.uuid4(), uuid.uuid4()
    principal = AccessPrincipal("user", str(uuid.uuid4()))
    session = _session(size=4, max_overflow=2)
    monkeypatch.setattr(cohort_execution, "_child_session_slot_count", lambda _: 2)
    monkeypatch.setattr(cohort_execution, "_child_session_slots", lambda *_: BoundedSemaphore(2))
    monkeypatch.setattr(cohort_execution, "Session", lambda _bind: MagicMock())
    monkeypatch.setattr(
        cohort_execution,
        "query_cohort_rows",
        lambda *_args, **_kwargs: [
            {
                "tenant": get_tenant_id(),
                "principal": get_access_principal(),
                "branch": current_project_branch_id(),
                "public": is_public_disclosure(),
            }
        ],
    )
    with (
        tenant_scope(tenant),
        principal_scope(principal),
        selected_branch_scope(branch),
        public_disclosure(),
    ):
        rows = cohort_execution.execute_cohort_jobs(
            session,
            jobs=[(None, []), (None, [])],
            project_id=uuid.uuid4(),
            tenant_id=tenant,
            property_names=["score"],
            request=object(),
            max_workers=2,
        )
    assert (
        rows == [{"tenant": tenant, "principal": principal, "branch": branch, "public": True}] * 2
    )


def test_parent_connection_runs_alongside_the_child_without_sharing_sessions(monkeypatch):
    parent = _session(size=2, max_overflow=0)
    monkeypatch.setattr(cohort_execution, "_child_session_slot_count", lambda _: 1)
    monkeypatch.setattr(cohort_execution, "_child_session_slots", lambda *_: BoundedSemaphore(1))
    monkeypatch.setattr(cohort_execution, "Session", lambda _bind: MagicMock())
    barrier = Barrier(2)
    parent_thread = get_ident()
    seen = []

    def query(session, *, query, **_kwargs):
        seen.append((query, session is parent, get_ident()))
        barrier.wait(timeout=3)
        return [{"query": query}]

    monkeypatch.setattr(cohort_execution, "query_cohort_rows", query)
    rows = cohort_execution.execute_cohort_jobs(
        parent,
        jobs=[("first", []), ("second", [])],
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        property_names=["score"],
        request=object(),
        max_workers=2,
    )
    assert rows == [{"query": "first"}, {"query": "second"}]
    assert ("first", True, parent_thread) in seen
    assert any(
        query == "second" and not is_parent and thread != parent_thread
        for query, is_parent, thread in seen
    )


def test_one_worker_limit_uses_only_the_parent_connection(monkeypatch):
    parent = _session(size=4, max_overflow=0)
    monkeypatch.setattr(cohort_execution, "_child_session_slot_count", lambda _: 2)
    monkeypatch.setattr(cohort_execution, "Session", lambda _: pytest.fail("unexpected child"))
    monkeypatch.setattr(
        cohort_execution,
        "query_cohort_rows",
        lambda session, *, query, **_kwargs: [{"query": query, "parent": session is parent}],
    )
    rows = cohort_execution.execute_cohort_jobs(
        parent,
        jobs=[("first", []), ("second", [])],
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        property_names=["score"],
        request=object(),
        max_workers=1,
    )
    assert rows == [{"query": "first", "parent": True}, {"query": "second", "parent": True}]


@pytest.mark.parametrize(
    ("value_fields", "include_source_refs", "projection", "expected_query"),
    [
        (["last"], False, None, "last"),
        (["last", "last"], False, None, "last"),
        (["last"], True, None, "full"),
        (["last"], False, object(), "full"),
        (["last", "sum"], False, None, "full"),
        (None, False, None, "full"),
        (["first", "last"], False, object(), "first_last"),
        (["last", "first", "first"], False, object(), "first_last"),
        (["first", "last"], True, object(), "full"),
        (["first", "last"], False, None, "full"),
        (["first", "last", "count"], False, object(), "full"),
        (["first"], False, object(), "full"),
        (None, False, object(), "full"),
    ],
)
def test_matrix_query_only_omits_unrequested_statistics(
    monkeypatch, value_fields, include_source_refs, projection, expected_query
):
    captured = []
    monkeypatch.setattr(
        cohort_execution,
        "query_cohort_rows",
        lambda _session, **kwargs: captured.append(kwargs["query"]) or [],
    )
    cohort_execution.execute_cohort_jobs(
        MagicMock(),
        jobs=[(cohort_execution.SOURCE_MATRIX_COHORT_SUMMARY_QUERY, [])],
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        property_names=["score"],
        request=SimpleNamespace(
            value_fields=value_fields,
            include_source_refs=include_source_refs,
            projection=projection,
        ),
        max_workers=1,
    )
    queries = {
        "full": cohort_execution.SOURCE_MATRIX_COHORT_SUMMARY_QUERY,
        "last": cohort_execution.SOURCE_MATRIX_LAST_COHORT_SUMMARY_QUERY,
        "first_last": cohort_execution.SOURCE_MATRIX_FIRST_LAST_COHORT_SUMMARY_QUERY,
    }
    assert captured == [queries[expected_query]]
