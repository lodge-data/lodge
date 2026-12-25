"""Checkpoint durability must not depend on progress reporting.

The two were coupled: the checkpoint store was built only when a progress
reporter supplied a session factory. Only the worker supplies one, so every
headless run -- CLI, script, backfill -- wrote no checkpoints, and an
interrupted pass lost everything it had done.

That is not hypothetical. A 5h34m Codex adjudication pass on the archive corpus
checkpointed into the void and was lost in full when the run was stopped, even
though component_judge.py had per-packet checkpointing implemented the whole
time.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    _durable_session_factory,
)

pytestmark = pytest.mark.unit


def test_a_progress_factory_is_used_as_given() -> None:
    """When the worker supplies one, nothing changes."""

    sentinel = object()
    assert _durable_session_factory(None, sentinel) is sentinel  # type: ignore[arg-type]


def test_headless_runs_still_get_a_durable_factory(db_session: Session) -> None:
    """No progress reporter, but the caller's engine is enough to checkpoint on."""

    factory = _durable_session_factory(db_session, None)
    assert factory is not None
    with factory() as durable:
        assert durable is not db_session, "checkpoints must commit outside the run's transaction"
        assert durable.get_bind() is db_session.get_bind()


def test_a_session_with_no_bind_yields_no_factory() -> None:
    """Nothing to checkpoint on: return None so the caller can warn rather than
    construct a store that cannot write."""

    class _Unbound:
        def get_bind(self):  # noqa: ANN202
            return None

    assert _durable_session_factory(_Unbound(), None) is None  # type: ignore[arg-type]
