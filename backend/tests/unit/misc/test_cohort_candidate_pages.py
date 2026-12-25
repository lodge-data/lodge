"""Candidate pages must neither omit eligible rows nor advance past refusals."""

import sys
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy.exc import SQLAlchemyError

from backend.modules.ontology.timeseries.cohort_candidate_pages import (
    choose_candidate_strategy,
    read_candidate_pages,
    window_probes,
)


@pytest.mark.parametrize(
    ("counts", "filters", "expected"),
    [
        ([257, 257], [("gender", ["M"]), ("position", ["G", "F"])], (1, True, True, True, -1)),
        ([257, 5], [("gender", ["M"]), ("team", ["one"])], (1, False, False, False, 1)),
        ([5], [("team", [str(i) for i in range(9)])], (None, True, True, True, None)),
        ([SQLAlchemyError("sample failed")], [("team", ["one"])], (0, True, True, True, None)),
    ],
)
def test_worker_strategy_keeps_selective_filters_and_fails_safe(counts, filters, expected):
    class SampleSession:
        def __init__(self):
            self.counts = iter(counts)

        def begin_nested(self):
            return nullcontext()

        def execute(self, _statement, params):
            assert params["sample_limit"] == 257
            count = next(self.counts)
            if isinstance(count, Exception):
                raise count
            return SimpleNamespace(scalar_one=lambda: count)

    assert (
        choose_candidate_strategy(
            SampleSession(),
            lambda *_: (True, True, True),
            UUID(int=1),
            UUID(int=2),
            filters,
            True,
            256,
            8,
        )
        == expected
    )


def test_non_worker_strategy_does_not_sample():
    assert choose_candidate_strategy(
        None, lambda *_: (True, True, False), UUID(int=1), None, [("team", ["one"])], True, 256, 8
    ) == (0, True, True, False, None)


def row(source, *, overflow, usable=True, cursor=None):
    return SimpleNamespace(
        source_ref_id=source,
        entity_id=source,
        prefilter_overflow=overflow,
        probe_usable=usable,
        candidate_cursor=cursor,
    )


class Session:
    def __init__(self, pages):
        self.pages = iter(pages)
        self.calls = []

    def execute(self, statement, params):
        self.calls.append((str(statement), dict(params)))
        return SimpleNamespace(all=lambda: next(self.pages))


def params():
    return {"candidate_after": None, "source_id_after": None, "source_limit": 3}


@pytest.mark.parametrize(
    ("enabled", "available", "system_scope", "expected"),
    [
        (False, (True, True, True), True, (False, False, False)),
        (True, (False, True, True), False, (False, False, False)),
        (True, (True, False, True), False, (True, False, False)),
        (True, (True, True, True), False, (True, True, False)),
        (True, (False, False, True), True, (True, True, True)),
        (True, (True, True, False), True, (True, True, False)),
    ],
)
def test_rollout_requires_permissions_and_worker_scope(
    enabled, available, system_scope, expected, monkeypatch
):
    from backend.workers import access_context

    monkeypatch.setattr(access_context, "system_access_active", lambda: system_scope)
    calls = []

    class ProbeSession:
        def execute(self, statement, parameters):
            calls.append((str(statement), parameters))
            return SimpleNamespace(one=lambda: available)

    assert window_probes(ProbeSession(), enabled) == expected
    assert len(calls) == int(enabled)


def test_request_does_not_import_the_worker_entrypoint(monkeypatch):
    monkeypatch.delitem(sys.modules, "backend.workers.access_context", raising=False)

    class ProbeSession:
        def execute(self, _statement, _parameters):
            return SimpleNamespace(one=lambda: (True, True, False))

    assert window_probes(ProbeSession(), True) == (True, True, False)
    assert "backend.workers.access_context" not in sys.modules


def test_pages_continue_past_candidates_rejected_by_the_governed_read():
    first, cursor, last = (UUID(int=n) for n in (1, 2, 3))
    session = Session([[row(first, overflow=True, cursor=cursor)], [row(last, overflow=False)]])
    result = read_candidate_pages(
        session, query="SELECT 1", fallback="SELECT 2", params=params(), paged=True
    )
    assert [r.source_ref_id for r in result] == [first, last]
    assert session.calls[1][1] == {
        "candidate_after": cursor,
        "source_id_after": cursor,
        "source_limit": 2,
    }


def test_unusable_probe_restarts_complete_read_from_the_original_cursor():
    first, cursor, complete = (UUID(int=n) for n in (1, 2, 3))
    session = Session(
        [
            [row(first, overflow=True, cursor=cursor)],
            [row(None, overflow=True, usable=False)],
            [complete],
        ]
    )
    result = read_candidate_pages(
        session, query="SELECT 1", fallback="SELECT 2", params=params(), paged=True
    )
    assert result == [complete]
    assert session.calls[-1] == ("SELECT 2", params())


def test_oversized_broad_probe_retries_filtered_candidates_from_the_start():
    first, cursor = UUID(int=1), UUID(int=2)
    session = Session(
        [
            [row(first, overflow=True, cursor=cursor)],
            [row(None, overflow=True, usable=False)],
            [row(first, overflow=False)],
        ]
    )
    result = read_candidate_pages(
        session,
        query="SELECT 1",
        fallback="SELECT 2",
        params={**params(), "selective_filters": "{}"},
        paged=True,
        retry_filters='{"team":["one"]}',
    )
    assert [item.source_ref_id for item in result] == [first]
    assert session.calls[-1][1] == {**params(), "selective_filters": '{"team":["one"]}'}


def test_pagination_cannot_silently_stop_without_progress():
    session = Session([[row(None, overflow=True, cursor=None)]])
    with pytest.raises(RuntimeError, match="did not advance"):
        read_candidate_pages(
            session, query="SELECT 1", fallback="SELECT 2", params=params(), paged=True
        )


def test_full_page_returns_without_skipping_the_next_page():
    sources = [UUID(int=n) for n in (1, 2, 3)]
    session = Session([[row(source, overflow=True, cursor=sources[-1]) for source in sources]])
    result = read_candidate_pages(
        session, query="SELECT 1", fallback="SELECT 2", params=params(), paged=True
    )
    assert [r.source_ref_id for r in result] == sources
    assert len(session.calls) == 1


def test_legacy_probe_overflow_restarts_the_complete_read():
    complete = UUID(int=3)
    session = Session([[row(None, overflow=True)], [complete]])
    assert read_candidate_pages(
        session, query="SELECT 1", fallback="SELECT 2", params=params(), paged=False
    ) == [complete]
    assert session.calls[-1] == ("SELECT 2", params())


def test_repeated_cursor_fails_instead_of_looping_forever():
    cursor = UUID(int=2)
    session = Session([[row(None, overflow=True, cursor=cursor)]])
    with pytest.raises(RuntimeError, match="did not advance"):
        read_candidate_pages(
            session,
            query="SELECT 1",
            fallback="SELECT 2",
            params={"candidate_after": cursor, "source_id_after": cursor, "source_limit": 3},
            paged=True,
        )
