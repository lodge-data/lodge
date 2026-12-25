"""Mid-run entity retirement must drop candidates, not kill the run.

Operator repairs (accepted merges) retire entities while a remote-scored
batch is still in flight. The persist path re-verifies entity existence at
flush time, drops candidates whose endpoints were merged away, and retries
once behind a SAVEPOINT if a retirement lands between the check and the
flush — instead of dying on an FK IntegrityError.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from backend.modules.ontology.identity_resolution.common import (
    persist_candidates_tolerating_retirement,
)

pytestmark = pytest.mark.unit


class _StubSession:
    """Session whose entity-existence query returns a fixed id set.

    ``flush_failures`` simulates retirements landing between the existence
    check and the flush: the first N flushes raise IntegrityError, after
    which ``present_ids`` shrinks by ``retire_on_failure``.
    """

    def __init__(
        self,
        present_ids: set[uuid.UUID],
        *,
        flush_failures: int = 0,
        retire_on_failure: set[uuid.UUID] | None = None,
    ) -> None:
        self.present_ids = set(present_ids)
        self.queries = 0
        self.flushed: list[list[SimpleNamespace]] = []
        self._flush_failures = flush_failures
        self._retire_on_failure = retire_on_failure or set()
        self._pending: list[SimpleNamespace] = []

    def exec(self, _stmt):  # noqa: ANN001, ANN202 - mirrors sqlmodel Session.exec
        self.queries += 1
        return SimpleNamespace(all=lambda: list(self.present_ids))

    @contextmanager
    def begin_nested(self):  # noqa: ANN202 - mirrors Session.begin_nested
        try:
            yield self
        except Exception:
            self._pending = []
            raise

    def add_all(self, candidates) -> None:  # noqa: ANN001
        self._pending = list(candidates)

    def flush(self) -> None:
        if self._flush_failures > 0:
            self._flush_failures -= 1
            self.present_ids -= self._retire_on_failure
            raise IntegrityError("INSERT", {}, Exception("fk violation"))
        self.flushed.append(self._pending)
        self._pending = []


def _candidate(source_id: uuid.UUID, candidate_id: uuid.UUID) -> SimpleNamespace:
    return SimpleNamespace(
        source_entity_id=source_id,
        candidate_entity_id=candidate_id,
        evidence={},
        explanation="",
    )


def test_candidates_with_retired_entities_are_dropped_and_counted() -> None:
    kept_a, kept_b, retired = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    session = _StubSession(present_ids={kept_a, kept_b})
    survivors, dropped = persist_candidates_tolerating_retirement(
        session,  # type: ignore[arg-type]
        candidates=[
            _candidate(kept_a, kept_b),
            _candidate(kept_a, retired),
            _candidate(retired, kept_b),
        ],  # type: ignore[arg-type]
        run_id=uuid.uuid4(),
    )
    assert [(c.source_entity_id, c.candidate_entity_id) for c in survivors] == [(kept_a, kept_b)]
    assert dropped == 2
    assert session.flushed == [survivors]


def test_all_entities_present_flushes_batch_unchanged() -> None:
    kept_a, kept_b = uuid.uuid4(), uuid.uuid4()
    session = _StubSession(present_ids={kept_a, kept_b})
    batch = [_candidate(kept_a, kept_b)]
    survivors, dropped = persist_candidates_tolerating_retirement(
        session,  # type: ignore[arg-type]
        candidates=batch,  # type: ignore[arg-type]
        run_id=uuid.uuid4(),
    )
    assert survivors == batch
    assert dropped == 0
    assert session.flushed == [batch]


def test_empty_batch_skips_the_existence_query() -> None:
    session = _StubSession(present_ids=set())
    survivors, dropped = persist_candidates_tolerating_retirement(
        session,  # type: ignore[arg-type]
        candidates=[],
        run_id=uuid.uuid4(),
    )
    assert survivors == []
    assert dropped == 0
    assert session.queries == 0
    assert session.flushed == []


def test_retirement_between_check_and_flush_refilters_and_retries() -> None:
    kept_a, kept_b, racy = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    session = _StubSession(
        present_ids={kept_a, kept_b, racy},
        flush_failures=1,
        retire_on_failure={racy},
    )
    survivors, dropped = persist_candidates_tolerating_retirement(
        session,  # type: ignore[arg-type]
        candidates=[_candidate(kept_a, kept_b), _candidate(kept_a, racy)],  # type: ignore[arg-type]
        run_id=uuid.uuid4(),
    )
    assert [(c.source_entity_id, c.candidate_entity_id) for c in survivors] == [(kept_a, kept_b)]
    assert dropped == 1
    assert session.flushed == [survivors]


def test_persistent_integrity_error_is_raised_after_retries() -> None:
    kept_a, kept_b = uuid.uuid4(), uuid.uuid4()
    session = _StubSession(present_ids={kept_a, kept_b}, flush_failures=10)
    with pytest.raises(IntegrityError):
        persist_candidates_tolerating_retirement(
            session,  # type: ignore[arg-type]
            candidates=[_candidate(kept_a, kept_b)],  # type: ignore[arg-type]
            run_id=uuid.uuid4(),
        )
